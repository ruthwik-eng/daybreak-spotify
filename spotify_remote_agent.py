"""Run owner-approved Spotify dashboard commands from this Windows laptop."""

from __future__ import annotations

import json
import logging
import os
import queue
import re
import sys
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any

import spotipy
from dotenv import load_dotenv
from firebase_admin import credentials, firestore, get_app, initialize_app
from spotipy.exceptions import SpotifyException, SpotifyOauthError
from google.api_core.exceptions import FailedPrecondition
from google.cloud.firestore_v1.base_query import FieldFilter
from spotipy.oauth2 import SpotifyOAuth

import play_friday_devotional as alarm
from health_monitor import power_status, notify
from scheduler import LIKED_SONGS, ONLINE_V2, default_schedule, sync_windows, validate_schedule
from remote_sync import publish_events, push_notification

PROJECT_DIR = Path(__file__).resolve().parent
LIBRARY_PREVIEW = PROJECT_DIR / ".alarm-state" / "playlist-preview.json"
LIBRARY_REFRESH = threading.Event()
FIREBASE_CONFIG_PATH = PROJECT_DIR / "firebase-control.json"
LOG_PATH = PROJECT_DIR / "spotify_remote_agent.log"
HEARTBEAT_SECONDS = 15
COMMAND_MAX_AGE_SECONDS = 45
FIREBASE_APP_NAME = "spotify-dashboard-remote-agent"
LOGGER = logging.getLogger("spotify_remote_agent")
PROXY_VARS = ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy",
              "ALL_PROXY", "all_proxy")


def configure_logging() -> None:
    LOGGER.setLevel(logging.INFO)
    LOGGER.handlers.clear()
    handler = logging.FileHandler(LOG_PATH, encoding="utf-8")
    handler.setFormatter(logging.Formatter(
        "%(asctime)s | %(levelname)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    ))
    LOGGER.addHandler(handler)
    LOGGER.propagate = False
    if sys.stderr is None:  # pythonw has no console. Keep run.log free for cmd.exe.
        sys.stderr = sys.stdout = handler.stream

    alarm.LOGGER.handlers.clear()
    alarm.LOGGER.setLevel(logging.INFO)
    alarm.LOGGER.addHandler(handler)
    alarm.LOGGER.propagate = False


def clear_broken_proxies() -> None:
    for name in PROXY_VARS:
        value = os.environ.get(name, "").lower()
        if "127.0.0.1:9" in value or "localhost:9" in value:
            os.environ.pop(name, None)
            LOGGER.info("Removed broken proxy setting: %s", name)


def connect_firestore() -> tuple[Any, Any]:
    if not FIREBASE_CONFIG_PATH.is_file():
        raise RuntimeError("firebase-control.json is missing.")
    config = json.loads(FIREBASE_CONFIG_PATH.read_text(encoding="utf-8"))
    project_id = str(config.get("project_id", "")).strip()
    key_path = Path(str(config.get("service_account_file", "")))
    if not key_path.is_absolute():
        key_path = PROJECT_DIR / key_path
    if not project_id or not key_path.is_file():
        raise RuntimeError(
            "Firebase project ID or local service account key is not configured."
        )

    try:
        app = get_app(FIREBASE_APP_NAME)
    except ValueError:
        app = initialize_app(
            credentials.Certificate(str(key_path)),
            {"projectId": project_id},
            name=FIREBASE_APP_NAME,
        )

    collection = str(config.get("collection", "automation"))
    db = firestore.client(app=app)
    return db, db.collection(collection).document("remote")


# Playback requests are serialized; status and schedule syncing run independently.
def create_status_client(sp: spotipy.Spotify) -> spotipy.Spotify:
    """Use a separate, short-timeout session for display-only status reads."""
    return spotipy.Spotify(
        auth_manager=sp.auth_manager,
        requests_timeout=5,
        retries=0,
    )


def create_spotify_client() -> spotipy.Spotify:
    load_dotenv(alarm.ENV_PATH)
    config = alarm.load_config()
    auth = SpotifyOAuth(
        client_id=config.client_id,
        client_secret=config.client_secret,
        redirect_uri=config.redirect_uri,
        scope=alarm.SCOPES,
        cache_path=str(alarm.TOKEN_CACHE_PATH),
        open_browser=False,
        requests_timeout=20,
    )
    cached = auth.get_cached_token()
    if cached is None:
        raise RuntimeError(
            "No Spotify token is cached. Run the devotional script manually "
            "and finish Spotify authorization first."
        )
    if auth.validate_token(cached) is None:
        raise RuntimeError(
            "The cached Spotify token does not include playback permissions. "
            "Run the devotional script manually to authorize it."
        )
    # Never replay a possibly successful skip after a lost HTTP response.
    return spotipy.Spotify(auth_manager=auth, requests_timeout=8, retries=0, status_retries=0)


def playlist_library(client, plan, *, full_access=False, preview=()):
    """List metadata only. Include scheduled playlists even if not followed."""
    items = {}
    size = 0
    truncated = False
    def add(row):
        nonlocal size, truncated
        if not isinstance(row, dict):
            return
        pid = row.get("id")
        if not isinstance(pid, str) or not re.fullmatch("[A-Za-z0-9]{22}", pid) or pid in items:
            return
        images = row.get("images") or []
        image = next((i.get("url") for i in images if i and i.get("url")), "")
        item = {"id":pid, "name":str(row.get("name") or "Untitled playlist")[:256],
                "artwork":image if len(image) <= 2048 else ""}
        # Leave space for Firestore field names and document overhead.
        size += len(json.dumps(item))
        if size > 800000:
            truncated = True
            return
        items[pid] = item

    offset = 0
    while not truncated:
        try:
            page = client.current_user_playlists(limit=50, offset=offset)
        except SpotifyException as exc:
            if full_access or exc.http_status != 403:
                raise
            break
        rows = page.get("items") or []
        for row in rows:
            add(row)
        if not rows or not page.get("next"):
            break
        offset += len(rows)
    if not full_access:
        for row in preview:
            add(row)
    for day in plan["days"].values():
        if day["playlist"] == LIKED_SONGS:
            continue
        pid = day["playlist"].split(":")[-1]
        if pid in items or truncated:
            continue
        try:
            add(client.playlist(pid, fields="id,name,images"))
        except SpotifyException as exc:
            if exc.http_status not in (403,404):
                raise
    liked_count = None
    if full_access:
        liked_count = client.current_user_saved_tracks(limit=1)["total"]
    message = f"{len(items)} playlists" + (" from Spotify." if full_access else " in preview.")
    if truncated:
        message += " Library too large to show all playlists."
    return {"playlists":list(items.values()), "message":message,
            "libraryConnected":full_access, "likedCount":liked_count}


def library_error(exc):
    if isinstance(exc, SpotifyException) and exc.http_status == 403:
        if "not registered" in str(exc):
            return ("Spotify blocked this account. Sign in as the Spotify app owner in your "
                    "default browser or check User Management in the Developer Dashboard, "
                    "then reconnect the library.")
        return "Spotify denied read access. Reconnect the library and approve all three permissions."
    return "Cannot sync the library. Check the laptop connection or reconnect Spotify."


def sync_library_data(sp, plan):
    error = ""
    try:
        reader = alarm.library_client()
        if reader is not None:
            return playlist_library(reader, plan, full_access=True)
    except (SpotifyException, SpotifyOauthError) as exc:
        if isinstance(exc, SpotifyException) and exc.http_status not in (401, 403):
            raise
        error = library_error(exc)
    preview = []
    if LIBRARY_PREVIEW.is_file():
        preview = json.loads(LIBRARY_PREVIEW.read_text(encoding="utf-8"))
    data = playlist_library(create_status_client(sp), plan, preview=preview)
    if error:
        data["message"] += " " + error
    return data


def connect_devices(sp: spotipy.Spotify) -> list[dict[str, Any]]:
    """Only Spotify Connect targets that can accept a transfer."""
    targets = {}
    for device in sp.devices().get("devices") or []:
        if not isinstance(device, dict) or device.get("is_restricted"):
            continue
        device_id = device.get("id")
        if isinstance(device_id, str) and device_id.strip() and len(device_id) <= 256:
            targets[device_id] = device
    return list(targets.values())


def spotify_status(sp: spotipy.Spotify | None) -> dict[str, Any]:
    result: dict[str, Any] = {
        "spotifyRunning": alarm._is_spotify_running(),
        "spotifyApiReady": False,
        "deviceName": "No device",
        "activeDeviceId": None,
        "devices": [],
        "deviceError": "",
        "isPlaying": False,
        "trackName": "Nothing Playing",
        "artistNames": "Spotify is idle or paused",
        "volumePercent": None,
        "artwork": "",
        "durationMs": 0,
        "progressMs": 0,
        "trackId": "",
        "lastError": "",
    }
    if sp is None:
        result["lastError"] = "Spotify authorization is not ready."
        return result

    try:
        playback = sp.current_playback()
        sampled = time.monotonic()
        result["spotifyApiReady"] = True
        try:
            devices = connect_devices(sp)
        except Exception:
            # Discovery can fail while Spotify still has a working playback session.
            LOGGER.warning("Spotify Connect discovery failed.", exc_info=True)
            devices = []
            result["deviceError"] = "Could not list devices. Refresh to try again."
        result["devices"] = [{"id": d["id"], "name": str(d.get("name") or "Spotify device"),
                              "type": str(d.get("type") or "Device")} for d in devices]
        current = (playback or {}).get("device") or {}
        device = next((d for d in devices if d.get("is_active")), None)
        if not device and current.get("is_active", True):
            device = current
        if device:
            result["deviceName"] = str(device.get("name") or "Spotify device")
            if not device.get("is_restricted"):
                result["activeDeviceId"] = device.get("id")
                if device.get("supports_volume", True):
                    result["volumePercent"] = device.get("volume_percent")
        if playback:
            item = playback.get("item") or {}
            images = (item.get("album") or {}).get("images") or []
            result["artwork"] = images[0].get("url", "") if images else ""
            result["trackId"] = item.get("id") or ""
            result["durationMs"] = item.get("duration_ms") or 0
            result["progressMs"] = playback.get("progress_ms") or 0
            result["isPlaying"] = bool(playback.get("is_playing"))
            if result["isPlaying"]:
                result["progressMs"] += int((time.monotonic()-sampled)*1000)
            result["trackName"] = str(item.get("name") or "Nothing Playing")
            artists = item.get("artists") or []
            result["artistNames"] = ", ".join(
                str(artist.get("name")) for artist in artists if artist.get("name")
            ) or ("Playing" if result["isPlaying"] else "Spotify is idle or paused")
    except Exception as exc:
        result["lastError"] = public_error(exc)
    return result


class DeviceSwitchError(Exception):
    """A safe, user-facing failure when selecting a Spotify Connect target."""


class LibraryError(Exception):
    """A safe message for the track browser."""


def public_error(exc):
    if isinstance(exc, LibraryError):
        return str(exc)
    if isinstance(exc, DeviceSwitchError):
        return str(exc)
    if isinstance(exc, (SpotifyOauthError, alarm.AuthenticationError)) or getattr(exc, "http_status", None) == 401:
        return "Spotify needs authorization. Sign in again on the laptop."
    if getattr(exc, "http_status", None) == 403:
        return "Spotify refused the action. Check Premium, permissions and device restrictions."
    if isinstance(exc, (alarm.NoDeviceError, ValueError)):
        return "No suitable device, stale track, or invalid control value. Refresh Spotify."
    return "Spotify request failed. Check the laptop connection and agent log."

def _available_device(sp: spotipy.Spotify) -> dict[str, Any]:
    devices = connect_devices(sp)
    if not devices:
        raise RuntimeError("No controllable Spotify device is available.")
    return next((d for d in devices if d.get("is_active")), devices[0])


def _device_for_action(sp: spotipy.Spotify, playback: dict[str, Any] | None = None) -> str:
    current_device = (playback or {}).get("device") or {}
    if current_device.get("id"):
        return str(current_device["id"])
    return str(_available_device(sp)["id"])


def switch_device(sp: spotipy.Spotify, device_id: str) -> str:
    # Device IDs can disappear or change between rendering the list and a click.
    targets = connect_devices(sp)
    target = next((d for d in targets if d["id"] == device_id), None)
    if not target:
        raise DeviceSwitchError("That device is unavailable. Open Spotify on it and refresh Devices.")
    name = target.get("name") or "that device"
    if target.get("is_active"):
        return f"Already connected to {name}."
    try:
        sp.transfer_playback(device_id=device_id, force_play=False)
    except SpotifyException as exc:
        if exc.http_status == 404:
            raise DeviceSwitchError("Device disconnected. Open Spotify on it and refresh Devices.") from exc
        raise
    # Confirm the handoff without repeating it, changing volume or forcing play.
    for delay in (0.3, 0.7, 1.2):
        time.sleep(delay)
        if any(d["id"] == device_id and d.get("is_active") for d in connect_devices(sp)):
            return f"Connected to {name}."
    raise DeviceSwitchError("Spotify hasn't confirmed the switch. Refresh Devices to check.")


BROWSE_ACTIONS = ("browse_tracks", "search_tracks")


def track_page(reader, action, command):
    """Fetch a bounded page of display metadata. Never send Spotify tokens or audio."""
    offset = command.get("offset")
    search = action == "search_tracks"
    if type(offset) is not int or not 0 <= offset <= (990 if search else 100000):
        raise ValueError("Invalid offset.")
    if reader is None:
        raise LibraryError("Connect your Spotify library on the laptop first.")
    try:
        if search:
            query = command.get("query")
            if not isinstance(query, str) or not 1 <= len(query.strip()) <= 120:
                raise ValueError("Invalid search.")
            page = reader.search(q=query.strip(), type="track", limit=10, offset=offset)["tracks"]
        else:
            source = command.get("source")
            if source == "liked":
                page = reader.current_user_saved_tracks(limit=50, offset=offset)
            elif isinstance(source, str) and re.fullmatch("[A-Za-z0-9]{22}", source):
                page = reader.playlist_items(source, limit=50, offset=offset, additional_types=("track",))
            else:
                raise ValueError("Invalid playlist.")
    except SpotifyException as exc:
        if exc.http_status in (403, 404):
            raise LibraryError("Spotify did not share these tracks. Try searching for a song instead.") from exc
        if exc.http_status == 429:
            raise LibraryError("Spotify is limiting requests. Please try again later.") from exc
        raise

    rows = page.get("items") or []
    tracks = []
    for row in rows:
        if not isinstance(row, dict) or row.get("is_local"):
            continue
        track = row if search else row.get("item") or row.get("track")
        if (not isinstance(track, dict) or track.get("type") != "track"
                or track.get("is_local")
                or not re.fullmatch("[A-Za-z0-9]{22}", track.get("id") or "")):
            continue
        artists = ", ".join(a["name"] for a in track.get("artists") or [] if a and a.get("name"))
        images = (track.get("album") or {}).get("images") or []
        tracks.append({"id":track["id"], "name":str(track.get("name") or "Untitled")[:256],
                       "available":track.get("is_playable") is not False,
                       "artists":artists[:256], "duration":track.get("duration_ms") or 0,
                       "artwork":images[-1]["url"][:2048] if images else ""})
    end = offset + len(rows)
    more = bool(rows and page.get("next") and end <= (990 if search else 100000))
    return {"tracks":tracks, "nextOffset":end if more else None, "total":page.get("total", end)}


def execute_command(sp: spotipy.Spotify, action: str, command: dict[str, Any]) -> str:
    if action == "play_track":
        target, ids = command.get("deviceId"), command.get("trackIds")
        if (not isinstance(target, str) or not 1 <= len(target) <= 256
                or not isinstance(ids, list) or not 1 <= len(ids) <= 50
                or not all(isinstance(t, str) and re.fullmatch("[A-Za-z0-9]{22}", t) for t in ids)):
            raise ValueError("Invalid track selection.")
        sp.start_playback(device_id=target, uris=["spotify:track:" + t for t in ids], position_ms=0)
        return "Playback requested on Spotify."
    if action == "refresh_library":
        LIBRARY_REFRESH.set()
        return "Playlist refresh requested."
    if action == "transfer":
        return switch_device(sp, command.get("deviceId"))
    if action == "refresh_devices":
        # The command worker triggers an immediate status refresh after each action.
        return "Device refresh requested."
    if action == "check":
        sp.devices()
        return "Laptop and Spotify responded. No playback changes."
    if action == "play_today":
        plan = current_plan()
        today = datetime.now().strftime("%A").lower()
        alarm.ensure_spotify_running()
        device = alarm.wait_for_device(sp, laptop_only=True)
        alarm.start_playlist(sp, device, plan["days"][today]["playlist"])
        return f"Started the {today} playlist on the laptop."

    # Spotify Connect targets the active device when no device ID is specified.
    if action == "next":
        sp.next_track()
        return "Skipped to the next track."
    if action == "previous":
        sp.previous_track()
        return "Returned to the previous track."
    if action == "set_volume":
        volume = command.get("volumePercent")
        if type(volume) is not int or not 0 <= volume <= 100:
            raise ValueError("Invalid volume.")
        target = command.get("deviceId")
        if target is not None:
            if not isinstance(target, str) or not 1 <= len(target) <= 256:
                raise ValueError("Invalid device.")
            sp.volume(volume, device_id=target)
        else:
            sp.volume(volume)  # Existing clients send only a percentage.
        return f"Spotify volume set to {volume}%."
    if action == "pause":
        sp.pause_playback()
        return "Playback paused."
    if action == "resume":
        sp.start_playback()
        return "Playback resumed."
    if action == "seek":
        position = command.get("positionMs")
        pb = sp.current_playback() or {}
        item = pb.get("item") or {}
        if (not item.get("id") or item["id"] != command.get("trackId")
                or type(position) is not int or not 0 <= position < (item.get("duration_ms") or 0)):
            raise ValueError("Track changed or seek position is invalid.")
        sp.seek_track(position, device_id=_device_for_action(sp, pb))
        return "Position updated."
    if action == "toggle_playback":  # Compatibility with the live dashboard.
        playback = sp.current_playback() or {}
        if not playback.get("item"):
            return execute_command(sp, "play_today", command)
        device_id = _device_for_action(sp, playback)
        if playback.get("is_playing"):
            sp.pause_playback(device_id=device_id)
            return "Playback paused."
        sp.start_playback(device_id=device_id)
        return "Playback resumed."
    raise ValueError("Unsupported dashboard command.")


def current_plan():
    from firebase_control import read_settings
    _, plan = read_settings()
    return default_schedule(alarm.PLAYLISTS_BY_DAY) if plan is None else validate_schedule(plan)


def fresh(snapshot, data):
    """Both timestamps come from Firestore. A slow laptop clock is irrelevant."""
    stamp = data.get("requestedAt")
    if not isinstance(stamp, datetime) or not stamp.tzinfo:
        return False
    return 0 <= (snapshot.read_time - stamp).total_seconds() <= COMMAND_MAX_AGE_SECONDS


def process_command(ref, request_id, sp, *, legacy=False, session=None):
    """Conditionally claim before Spotify I/O. Only the winning agent can execute."""
    stamp = firestore.SERVER_TIMESTAMP
    for _ in range(3):
        snapshot = ref.get(retry=None, timeout=5)
        data = snapshot.to_dict() or {}
        if legacy:
            if data.get("requestId") != request_id or data.get("completedRequestId") == request_id:
                return
            if data.get("processingRequestId") == request_id:
                return
        elif data.get("status") != "sent":
            return
        valid = fresh(snapshot, data) and (legacy or data.get("session") == session)
        if not valid:
            state, message = "expired", "That command is no longer current. Send it again."
        elif sp is None:
            state, message = "error", "Sign in to Spotify on the laptop."
        else:
            state, message = "received", "Received by laptop."
        claim = ({"processingRequestId": request_id, "commandStatus": "running",
                  "commandMessage": "Running command...", "commandUpdatedAt": stamp}
                 if legacy else {"status": state, "message": message, "updatedAt": stamp})
        if state != "received" and legacy:
            claim.update(completedRequestId=request_id, processingRequestId="",
                         commandStatus=state, commandMessage=message)
        try:
            claimed = ref.update(claim, option=firestore.LastUpdateOption(snapshot.update_time),
                                 retry=None, timeout=4)
            break
        except FailedPrecondition:
            continue
    else:
        raise RuntimeError("Could not claim the latest command safely.")
    if state != "received":
        LOGGER.warning("Command %s: %s", request_id, state)
        return

    started = time.monotonic()
    page = None
    try:
        if not legacy:
            claimed = ref.update({"status": "running", "message": "Executing on Spotify.",
                                  "updatedAt": stamp}, retry=None, timeout=4)
        if (claimed.update_time - data["requestedAt"]).total_seconds() > COMMAND_MAX_AGE_SECONDS:
            state, message = "expired", "Command expired before execution."
        elif not legacy and data.get("action") in BROWSE_ACTIONS:
            page = track_page(alarm.library_client(), data["action"], data)
            state, message = "success", "Songs loaded."
        else:
            message = execute_command(sp, data.get("action"), data)
            state = "success"
    except Exception as exc:
        LOGGER.exception("Remote command failed: %s", request_id)
        state, message = "error", public_error(exc)
    LOGGER.info("Command %s %s in %.2fs (%s).", data.get("action"), request_id,
                time.monotonic() - started, state)
    result = ({"completedRequestId": request_id, "processingRequestId": "",
               "commandStatus": state, "commandMessage": message, "commandUpdatedAt": stamp}
              if legacy else {"status": state, "message": message, "updatedAt": stamp})
    if page is not None:
        result["page"] = page
    # Retry the receipt, never the Spotify action.
    for attempt in range(3):
        try:
            ref.update(result, retry=None, timeout=4)
            return
        except Exception:
            if attempt == 2:
                raise
            time.sleep(0.5)


def publish_legacy_status(remote, status):
    """The original site shares volumePercent between commands and status."""
    snap = remote.get(retry=None, timeout=4)
    data = snap.to_dict() or {}
    fields = {k: status[k] for k in (
        "spotifyRunning", "spotifyApiReady", "deviceName", "isPlaying", "trackName",
        "artistNames", "volumePercent", "lastError")}
    if data.get("action") == "set_volume" and data.get("requestId") != data.get("completedRequestId"):
        fields.pop("volumePercent")
    fields.update(lastSeenAt=firestore.SERVER_TIMESTAMP, agentVersion=2, agentOnline=True)
    if not snap.exists:
        remote.create(fields, timeout=4, retry=None)
        return
    try:
        remote.update(fields, option=firestore.LastUpdateOption(snap.update_time),
                      timeout=4, retry=None)
    except FailedPrecondition:
        # A new command or receipt won. Leave it intact until the next refresh.
        pass


def run():
    import uuid
    configure_logging()
    clear_broken_proxies()
    LOGGER.info("Spotify dashboard remote agent starting (v2, legacy compatible).")
    db, remote = connect_firestore()
    collection = remote.parent
    health = collection.document("agentHealth")
    player = collection.document("playerStatus")
    pending = db.collection("commands").where(filter=FieldFilter("status", "==", "sent"))
    session = uuid.uuid4().hex
    refresh = threading.Event()
    changes = queue.Queue()
    browsing = queue.Queue()
    sp = None
    live_v2 = ONLINE_V2.is_file()
    sync_state = {}
    watches = []

    def receive(snapshots, _changes, _read_time):
        try:
            for snap in snapshots if isinstance(snapshots, (list, tuple)) else [snapshots]:
                if not snap.exists:
                    continue
                row = snap.to_dict() or {}
                legacy = snap.reference.path == remote.path
                if legacy:
                    rid = row.get("requestId")
                    if not rid or rid in (row.get("completedRequestId"), row.get("processingRequestId")):
                        continue
                else:
                    if row.get("status") != "sent":
                        continue
                    rid = snap.id
                work = browsing if not legacy and row.get("action") in BROWSE_ACTIONS else changes
                work.put((snap.reference, rid, legacy))
        except Exception:
            LOGGER.exception("Invalid command snapshot.")

    def commands(work=changes):
        while True:
            ref, rid, legacy = work.get()
            try:
                process_command(ref, rid, sp, legacy=legacy, session=session)
            except Exception:
                LOGGER.exception("Command receipt failed: %s", rid)
            finally:
                if work is changes:
                    refresh.set()

    def display():
        nonlocal sp
        status_client = None
        warned = False
        while True:
            refresh.clear()
            try:
                if sp is None:
                    try:
                        client = create_spotify_client()
                        status_client = create_status_client(client)
                        sp = client
                        LOGGER.info("Spotify OAuth cache is ready.")
                    except Exception:
                        LOGGER.exception("Spotify sign-in not ready; retrying.")
                status = spotify_status(status_client)
                if not status["spotifyApiReady"] and "authoriz" in status["lastError"]:
                    sp = status_client = None
                    if not warned:
                        notify(status["lastError"])
                        if live_v2:
                            push_notification(db, "Spotify needs authorization on the laptop.")
                        warned = True
                elif status["spotifyApiReady"]:
                    warned = False
                if refresh.is_set():
                    continue
                if live_v2:
                    player.set({**status, "session": session, "updatedAt": firestore.SERVER_TIMESTAMP},
                               timeout=5, retry=None)
                publish_legacy_status(remote, status)
            except Exception:
                LOGGER.exception("Display refresh failed.")
            refresh.wait(HEARTBEAT_SECONDS if sp else 30)

    def sync_library():
        library = collection.document("library")
        while True:
            LIBRARY_REFRESH.clear()
            if sp is None:
                LIBRARY_REFRESH.wait(5)
                continue
            delay = 900
            try:
                data = sync_library_data(sp, current_plan())
                library.set({**data, "updatedAt":firestore.SERVER_TIMESTAMP}, retry=None, timeout=6)
                LOGGER.info("Synced %d Spotify playlists.", len(data["playlists"]))
            except Exception as exc:
                LOGGER.warning("Playlist refresh failed: %s", type(exc).__name__)
                delay = 300
                try:
                    library.set({"message":"Showing last results. " + library_error(exc),
                                 "libraryConnected":False},
                                merge=True, retry=None, timeout=5)
                except Exception:
                    LOGGER.warning("Could not publish playlist sync status.")
            LIBRARY_REFRESH.wait(delay)

    def sync():
        applied = None
        last_check = 0
        while True:
            try:
                plan_doc = collection.document("schedule").get(retry=None, timeout=5)
                plan = (validate_schedule(plan_doc.to_dict()) if plan_doc.exists
                        else default_schedule(alarm.PLAYLISTS_BY_DAY))
                if applied != plan or time.monotonic() - last_check > 1800:
                    LOGGER.info("%s", sync_windows(plan))
                    applied, last_check = plan, time.monotonic()
                sync_state.update(scheduleApplied=plan, scheduleError="")
            except Exception:
                sync_state.update(scheduleError="Wake timer sync failed. Check the laptop agent log.")
                LOGGER.exception("Schedule sync failed; retaining last Windows timers.")
            try:
                publish_events(db)
            except Exception:
                LOGGER.exception("Unable to publish local alarm history.")
            time.sleep(15)

    def listen():
        for watch in watches:
            try:
                watch.unsubscribe()
            except Exception:
                LOGGER.warning("Listener already closed.")
        watches.clear()
        watches.append(remote.on_snapshot(receive))
        if live_v2:
            watches.append(pending.on_snapshot(receive))

    for name, worker in (("commands", commands), ("display", display)):
        threading.Thread(target=worker, name=name, daemon=True).start()
    if live_v2:
        # Spotify library reads must not delay playback controls.
        threading.Thread(target=commands, args=(browsing,), name="tracks", daemon=True).start()
        threading.Thread(target=sync, name="schedule", daemon=True).start()
        threading.Thread(target=sync_library, name="library", daemon=True).start()
    last_cycle = 0
    cycles = 0
    try:
        while True:
            now = time.monotonic()
            try:
                if (len(watches) != 1 + int(live_v2) or now - last_cycle > 35
                        or any(not w.is_active for w in watches)):
                    listen()
                    refresh.set()
                    LOGGER.info("Realtime command listener connected; v2=%s.", live_v2)
                heartbeat = {"agentOnline": True, "agentVersion": 2,
                             "lastSeenAt": firestore.SERVER_TIMESTAMP}
                if not cycles:
                    heartbeat["agentStartedAt"] = firestore.SERVER_TIMESTAMP
                if live_v2:
                    health.set({**heartbeat, **power_status(), **sync_state,
                                "session": session, "computer": os.environ.get("COMPUTERNAME", ""),
                                "localTime": datetime.now().astimezone().isoformat()},
                               merge=True, retry=None, timeout=4)
                elif not cycles:
                    remote.set(heartbeat, merge=True, retry=None, timeout=4)
                # A missed watch notification must not strand an otherwise healthy laptop.
                if cycles % 2 == 0:
                    receive([remote.get(timeout=4, retry=None)], None, None)
                    if live_v2:
                        receive(list(pending.stream(timeout=4, retry=None)), None, None)
                cycles += 1
                last_cycle = now
            except Exception:
                LOGGER.exception("Connection interrupted; retrying.")
            time.sleep(max(1, HEARTBEAT_SECONDS - (time.monotonic() - now)))
    finally:
        for watch in watches:
            watch.unsubscribe()


if __name__ == "__main__":
    if sys.argv[1:] == ["--connect-playlists"]:
        clear_broken_proxies()
        try:
            reader = alarm.library_client(interactive=True)
            reader.current_user_playlists(limit=1)
            reader.current_user_saved_tracks(limit=1)
        except (SpotifyException, SpotifyOauthError) as exc:
            sys.exit(library_error(exc))
        print("Playlist access enabled. Click Refresh in Daybreak > Playlists.")
        sys.exit(0)
    try:
        run()
    except KeyboardInterrupt:
        pass
    except Exception:
        configure_logging()
        LOGGER.exception("Remote agent could not start.")
        raise
