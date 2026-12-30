"""Start today's devotional playlist on an available Spotify device."""

from __future__ import annotations

import contextlib
import ctypes
import json
import logging
import secrets
import os
import subprocess
import sys
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Generator

import spotipy
from dotenv import load_dotenv
from spotipy.exceptions import SpotifyException, SpotifyOauthError, SpotifyStateError
from spotipy.oauth2 import SpotifyOAuth
from firebase_control import FirebaseControlError, read_settings
from scheduler import LIKED_SONGS, default_schedule, validate_schedule

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------
PROJECT_DIR = Path(__file__).resolve().parent
ENV_PATH = PROJECT_DIR / ".env"
TOKEN_CACHE_PATH = PROJECT_DIR / ".spotify_cache"
LIBRARY_CACHE = PROJECT_DIR / ".alarm-state" / "playlist-token.json"
LIBRARY_SCOPES = "playlist-read-private playlist-read-collaborative user-library-read"
LOG_PATH = PROJECT_DIR / "spotify_alarm.log"
RUN_LOG_PATH = PROJECT_DIR / "run.log"

# The long-running agent imports this module. It must not lock the batch log.
if __name__ == "__main__" and "pythonw" in sys.executable.lower():
    try:
        _log_fp = open(RUN_LOG_PATH, "a", encoding="utf-8", buffering=1)
        sys.stdout = _log_fp
        sys.stderr = _log_fp
    except Exception:
        pass

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------
# Keep playlist identifiers in an ignored local file, not in source control.
PLAYLISTS_PATH = PROJECT_DIR / "playlists.json"
PLAYLISTS_BY_DAY: dict[str, str] = json.loads(
    (PLAYLISTS_PATH if PLAYLISTS_PATH.exists() else PROJECT_DIR / "playlists.json.example")
    .read_text(encoding="utf-8-sig")
)

SCOPES = "user-read-playback-state user-modify-playback-state"
VOLUME_PERCENT = 100
DEVICE_WAIT_SECONDS = 90
DEVICE_POLL_SECONDS = 5
SPOTIFY_LAUNCH_WAIT_SECONDS = 25
MAX_PLAYBACK_TRACKS = 100
PLAYBACK_VERIFY_WAIT = 3
PLAYBACK_ATTEMPTS = 3
QUEUE_LOG_COUNT = 5

_CREATE_NO_WINDOW = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
_PROXY_VARS = ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy",
               "ALL_PROXY", "all_proxy")

LOGGER = logging.getLogger("spotify_alarm")

# ---------------------------------------------------------------------------
# Exceptions
# ---------------------------------------------------------------------------

class ConfigurationError(Exception):
    """Required local configuration is missing."""

class AuthenticationError(Exception):
    """Spotify authorization cannot be completed."""

class NoDeviceError(Exception):
    """No controllable Spotify device became available."""

class PlaybackError(Exception):
    """A Spotify playback command failed."""


# ---------------------------------------------------------------------------
# Data
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class SpotifyConfig:
    """Credentials loaded from the local .env file."""
    client_id: str
    client_secret: str
    redirect_uri: str


# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------

def configure_logging() -> None:
    """Set up dual logging to file and stdout."""
    LOGGER.setLevel(logging.INFO)
    LOGGER.handlers.clear()
    fmt = logging.Formatter("%(asctime)s | %(levelname)s | %(message)s",
                            datefmt="%Y-%m-%d %H:%M:%S")
    for handler in (logging.FileHandler(LOG_PATH, encoding="utf-8"),
                    logging.StreamHandler(sys.stdout)):
        handler.setFormatter(fmt)
        LOGGER.addHandler(handler)


# ---------------------------------------------------------------------------
# Configuration & Environment
# ---------------------------------------------------------------------------

def load_config() -> SpotifyConfig:
    """Load and validate credentials from .env."""
    load_dotenv(ENV_PATH)
    keys = ("SPOTIPY_CLIENT_ID", "SPOTIPY_CLIENT_SECRET", "SPOTIPY_REDIRECT_URI")
    values = {k: os.getenv(k, "").strip() for k in keys}

    missing = [k for k, v in values.items()
               if not v or v.lower().startswith("paste_")]
    if missing:
        raise ConfigurationError(
            f"Missing Spotify configuration: {', '.join(missing)}. "
            f"Copy {PROJECT_DIR / '.env.example'} to {ENV_PATH} and fill it in."
        )
    return SpotifyConfig(
        client_id=values["SPOTIPY_CLIENT_ID"],
        client_secret=values["SPOTIPY_CLIENT_SECRET"],
        redirect_uri=values["SPOTIPY_REDIRECT_URI"],
    )


def _clear_broken_proxies() -> None:
    """Remove dead localhost proxy settings that block Spotify API calls."""
    for name in _PROXY_VARS:
        val = os.environ.get(name, "").lower()
        if "127.0.0.1:9" in val or "localhost:9" in val:
            os.environ.pop(name, None)
            LOGGER.info("Removed broken proxy setting: %s", name)


# ---------------------------------------------------------------------------
# Windows Power Management
# ---------------------------------------------------------------------------

# SetThreadExecutionState flags
_ES_CONTINUOUS       = 0x80000000
_ES_SYSTEM_REQUIRED  = 0x00000001
_ES_DISPLAY_REQUIRED = 0x00000002


@contextlib.contextmanager
def _prevent_sleep() -> Generator[None, None, None]:
    """Prevent Windows from sleeping or suspending audio while the alarm runs.

    Uses SetThreadExecutionState to signal that the system and display are
    required. This stops Modern Standby from throttling audio output on the
    lock screen. The flag is cleared automatically when the context exits.
    """
    if sys.platform != "win32":
        yield
        return

    try:
        kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        flags = _ES_CONTINUOUS | _ES_SYSTEM_REQUIRED | _ES_DISPLAY_REQUIRED
        prev = kernel32.SetThreadExecutionState(flags)
        if prev:
            LOGGER.info("Prevented Windows sleep (SetThreadExecutionState).")
        else:
            LOGGER.warning("SetThreadExecutionState returned 0; sleep prevention may not work.")
    except Exception as exc:
        LOGGER.warning("Could not prevent Windows sleep: %s", exc)
        yield
        return

    try:
        yield
    finally:
        kernel32.SetThreadExecutionState(_ES_CONTINUOUS)  # restore defaults
        LOGGER.info("Restored Windows sleep policy.")


def _wake_display() -> None:
    """Send a tiny input event to wake the display without changing settings.

    On Windows 10/11 with Modern Standby, a locked + display-off PC may
    suspend the audio subsystem. This avoids permanent powercfg changes.
    """
    if sys.platform != "win32":
        return
    try:
        # MOUSEEVENTF_MOVE with a small move nudges the display/audio path awake.
        ctypes.windll.user32.mouse_event(0x0001, 1, 0, 0, 0)  # type: ignore[attr-defined]
        ctypes.windll.user32.mouse_event(0x0001, -1, 0, 0, 0)  # type: ignore[attr-defined]
        LOGGER.info("Sent display wake signal.")
    except Exception as exc:
        LOGGER.warning("Could not wake display: %s", exc)


# ---------------------------------------------------------------------------
# Process Management (Windows)
# ---------------------------------------------------------------------------

def _run_silent(args: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
    """Run a subprocess silently (no console window on Windows)."""
    return subprocess.run(
        args, capture_output=True, text=True, check=False,
        creationflags=_CREATE_NO_WINDOW, **kwargs,
    )


def _is_spotify_running() -> bool:
    """Check whether spotify.exe is currently running."""
    try:
        return "spotify.exe" in _run_silent(["tasklist"]).stdout.lower()
    except OSError:
        return False


def _launch_spotify() -> None:
    """Launch Spotify by running its executable directly, falling back to protocol handler."""
    LOGGER.info("Launching Spotify desktop client.")

    spotify_exe = os.path.expandvars(r"%APPDATA%\Spotify\Spotify.exe")
    if os.path.exists(spotify_exe):
        try:
            subprocess.Popen([spotify_exe], creationflags=_CREATE_NO_WINDOW)
            LOGGER.info("Launched Spotify via direct executable.")
        except OSError as exc:
            LOGGER.warning("Failed to launch Spotify executable directly: %s. Trying protocol handler...", exc)
            _launch_via_protocol()
    else:
        _launch_via_protocol()

    LOGGER.info("Waiting %ss for Spotify to register.", SPOTIFY_LAUNCH_WAIT_SECONDS)
    time.sleep(SPOTIFY_LAUNCH_WAIT_SECONDS)


def _launch_via_protocol() -> None:
    try:
        os.startfile("spotify:")
    except (AttributeError, OSError) as exc:
        LOGGER.warning("os.startfile failed (%s), trying fallback.", exc)
        try:
            subprocess.Popen(
                ["cmd", "/c", "start", "", "spotify:"],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                creationflags=_CREATE_NO_WINDOW,
            )
        except OSError as fb_exc:
            LOGGER.warning("Fallback launcher also failed: %s", fb_exc)


def ensure_spotify_running() -> None:
    """Ensure Spotify desktop is running, launching it if needed."""
    if _is_spotify_running():
        LOGGER.info("Spotify already running.")
        return
    _launch_spotify()


# ---------------------------------------------------------------------------
# Authentication
# ---------------------------------------------------------------------------

def authenticate(config: SpotifyConfig, *, interactive: bool = True) -> spotipy.Spotify:
    """Authenticate via OAuth and return an API client."""
    try:
        _clear_broken_proxies()
        auth = SpotifyOAuth(
            client_id=config.client_id,
            client_secret=config.client_secret,
            redirect_uri=config.redirect_uri,
            scope=SCOPES,
            cache_path=str(TOKEN_CACHE_PATH),
            open_browser=interactive,
            requests_timeout=10,
        )
        if auth.get_cached_token() is None:
            if not interactive:
                raise AuthenticationError("Sign in to Spotify locally before the next alarm.")
            LOGGER.info("No cached token found; browser will open for approval.")
        token = auth.get_access_token(as_dict=False)
        if not token:
            raise AuthenticationError("Spotify returned no access token.")
        LOGGER.info("Spotify authorization is ready.")
        if interactive:
            return spotipy.Spotify(auth_manager=auth, requests_timeout=20, retries=3)
        return spotipy.Spotify(auth_manager=auth, requests_timeout=6, retries=0, status_retries=0)
    except AuthenticationError:
        raise
    except (SpotifyOauthError, SpotifyStateError, OSError) as exc:
        LOGGER.error("Spotify authorization error detail: %s: %s", type(exc).__name__, exc)
        raise AuthenticationError(
            "Authorization failed. Run the script manually and approve permissions. "
            "Ensure redirect URI matches http://127.0.0.1:8888/callback."
        ) from exc
    except Exception as exc:
        LOGGER.error("Spotify authorization error detail: %s: %s", type(exc).__name__, exc)
        raise AuthenticationError(
            "Authorization failed. Check internet, proxy/VPN settings, "
            "and Spotify Developer redirect URI."
        ) from exc


# ---------------------------------------------------------------------------
# Device Discovery
# ---------------------------------------------------------------------------

def _device_label(device: dict[str, Any]) -> str:
    """Short human-readable label for a device."""
    name = device.get("name", "Unknown")
    kind = device.get("type", "unknown")
    state = "active" if device.get("is_active") else "inactive"
    return f"{name} ({kind}, {state})"


def laptop_devices(devices: list[dict[str, Any]]) -> list[dict[str, Any]]:
    name = os.environ.get("COMPUTERNAME", "").strip().casefold()
    matches = [d for d in devices if name and str(d.get("type")).casefold() == "computer"
               and str(d.get("name")).strip().casefold() == name]
    return matches if len(matches) == 1 else []


def wait_for_device(sp: spotipy.Spotify, *, laptop_only=False,
                    timeout=DEVICE_WAIT_SECONDS) -> dict[str, Any]:
    """Poll Spotify Connect until a controllable device appears."""
    deadline = time.monotonic() + timeout
    ever_succeeded = False

    LOGGER.info("Waiting for Spotify device (up to %ss).", timeout)

    while time.monotonic() < deadline:
        try:
            devices = sp.devices().get("devices", [])
            ever_succeeded = True
        except SpotifyException as exc:
            if getattr(exc, "http_status", None) in (401, 403):
                raise
            LOGGER.warning("Device lookup failed, retrying: %s", exc)
            time.sleep(DEVICE_POLL_SECONDS)
            continue

        if devices:
            LOGGER.info("Devices found: %s",
                        "; ".join(_device_label(d) for d in devices))

        controllable = [d for d in devices
                        if d.get("id") and not d.get("is_restricted")]
        if laptop_only:
            controllable = laptop_devices(controllable)
        if controllable:
            # Prefer an already-active device.
            chosen = next((d for d in controllable if d.get("is_active")),
                          controllable[0])
            LOGGER.info("Selected device: %s", _device_label(chosen))
            return chosen

        time.sleep(DEVICE_POLL_SECONDS)

    if not ever_succeeded:
        raise PlaybackError(
            "Spotify device lookup failed repeatedly. Check internet connection."
        )
    raise NoDeviceError(
        "No Spotify device found. Ensure Spotify desktop is installed, open, "
        "logged in, and connected to the internet."
    )


def _device_with_self_healing(sp: spotipy.Spotify) -> dict[str, Any]:
    """Try to find a device without force-closing Spotify."""
    try:
        return wait_for_device(sp)
    except NoDeviceError:
        if _is_spotify_running():
            LOGGER.warning(
                "Spotify is running but no controllable device appeared. "
                "Leaving Spotify open to avoid forced restarts."
            )
        raise


# ---------------------------------------------------------------------------
# Spotify Error Formatting
# ---------------------------------------------------------------------------

def _friendly_error(action: str, exc: SpotifyException) -> str:
    """Turn Spotify API errors into beginner-friendly messages."""
    status = getattr(exc, "http_status", None)
    detail = str(exc).lower()

    if status == 401:
        return (f"AUTH FAILED: Re-authorize Spotify locally. "
                f"Detail: {exc}")
    if status == 403 or "premium" in detail:
        return (f"PREMIUM REQUIRED while {action}. Confirm Premium account "
                f"and playback permissions. Detail: {exc}")
    if status == 404 or "no active device" in detail:
        return f"NO DEVICE while {action}. Open Spotify and retry. Detail: {exc}"
    return f"PLAYBACK FAILED while {action}. Detail: {exc}"


# ---------------------------------------------------------------------------
# Player Settings
# ---------------------------------------------------------------------------

def _apply_setting(label: str, action: Any) -> None:
    """Apply a non-fatal player setting (volume, shuffle, repeat)."""
    try:
        action()
        LOGGER.info("%s", label)
    except SpotifyException as exc:
        LOGGER.warning("%s", _friendly_error(label.lower(), exc))


def _configure_player(sp: spotipy.Spotify, device_id: str, *, delay=1) -> None:
    """Set volume, disable shuffle, and disable repeat."""
    settings = [
        (f"Volume set to {VOLUME_PERCENT}%.",
         lambda: sp.volume(VOLUME_PERCENT, device_id=device_id)),
        ("Shuffle disabled.",
         lambda: sp.shuffle(False, device_id=device_id)),
        ("Repeat disabled.",
         lambda: sp.repeat("off", device_id=device_id)),
    ]
    for label, action in settings:
        _apply_setting(label, action)
        if delay:
            time.sleep(delay)


# ---------------------------------------------------------------------------
# Playlist Tracks
# ---------------------------------------------------------------------------

def library_client(*, interactive=False):
    """Separate read-only grant. Never prompt during an alarm or background sync."""
    if not interactive and not LIBRARY_CACHE.is_file():
        return None
    config = load_config()
    auth = SpotifyOAuth(client_id=config.client_id, client_secret=config.client_secret,
                        redirect_uri=config.redirect_uri, scope=LIBRARY_SCOPES,
                        state=secrets.token_urlsafe(32), cache_path=str(LIBRARY_CACHE),
                        open_browser=interactive, show_dialog=interactive, requests_timeout=10)
    if interactive:
        LIBRARY_CACHE.parent.mkdir(exist_ok=True)
        auth.get_access_token(as_dict=False, check_cache=False)
    token = auth.validate_token(auth.cache_handler.get_cached_token())
    if not token:
        if interactive:
            raise RuntimeError("Library access not approved.")
        return None
    return spotipy.Spotify(auth=token["access_token"], requests_timeout=8, retries=0, status_retries=0)


def _extract_playlist_id(uri: str) -> str:
    """Extract the playlist ID from a spotify:playlist:ID URI."""
    if uri.endswith(":REPLACEWITHPLAYLISTID0"):
        raise PlaybackError("Set your own playlist URIs in playlists.json before starting playback.")
    parts = uri.split(":")
    if len(parts) == 3 and parts[1] == "playlist" and parts[2]:
        return parts[2]
    raise PlaybackError(f"Invalid playlist URI: {uri}")


def _fetch_track_uris(sp: spotipy.Spotify, playlist_uri: str) -> list[str]:
    """Fetch playable track URIs from a playlist (up to MAX_PLAYBACK_TRACKS)."""
    liked = playlist_uri == LIKED_SONGS
    playlist_id = None if liked else _extract_playlist_id(playlist_uri)
    reader = library_client() if liked else sp
    if reader is None:
        raise PlaybackError("Connect your Spotify library before using Liked Songs.")
    uris: list[str] = []
    offset = 0

    while len(uris) < MAX_PLAYBACK_TRACKS:
        try:
            if liked:
                page = reader.current_user_saved_tracks(limit=50, offset=offset)
            else:
                page = reader.playlist_items(
                    playlist_id, limit=100, offset=offset,
                    market="from_token", additional_types=("track",),
                )
        except SpotifyException as exc:
            if not liked and reader is sp and exc.http_status in (403, 404):
                # Some private playlists require the optional read-only grant.
                reader = library_client()
                if reader is not None and reader is not sp:
                    continue
            raise PlaybackError(
                _friendly_error("fetching playlist tracks", exc)
            ) from exc

        items = page.get("items") or []
        if not items:
            break

        for item in items:
            track = (item.get("track") or item.get("item")
                     if isinstance(item, dict) else None)
            if not isinstance(track, dict):
                continue
            if item.get("is_local") or track.get("is_local"):
                continue
            if track.get("type") != "track" or track.get("is_playable") is False:
                continue
            uri = track.get("uri", "")
            if isinstance(uri, str) and uri.startswith("spotify:track:"):
                uris.append(uri)
                if len(uris) >= MAX_PLAYBACK_TRACKS:
                    break

        offset += len(items)
        if not page.get("next"):
            break

    if not uris:
        raise PlaybackError(f"No playable tracks in playlist {playlist_uri}.")

    LOGGER.info("Found %d playable tracks.", len(uris))
    return uris


# ---------------------------------------------------------------------------
# Playback Verification
# ---------------------------------------------------------------------------

def _verify_playing(sp: spotipy.Spotify, valid_uris: set[str],
                    attempt: int, expected_device: str | None = None) -> bool:
    """Confirm Spotify is actively playing one of today's tracks."""
    try:
        pb = sp.current_playback()
    except SpotifyException as exc:
        LOGGER.warning("Playback check failed (attempt %d): %s", attempt, exc)
        return False

    if not isinstance(pb, dict):
        LOGGER.warning("No playback session after attempt %d.", attempt)
        return False
    if expected_device and (pb.get("device") or {}).get("id") != expected_device:
        LOGGER.warning("Playback is not on the requested laptop.")
        return False

    is_playing = pb.get("is_playing", False)
    item = pb.get("item") or {}
    name = item.get("name", "Unknown")
    uri = item.get("uri", "")
    LOGGER.info("Attempt %d: %s (%s) | is_playing: %s",
                attempt, name, uri, is_playing)

    if uri not in valid_uris:
        LOGGER.warning("Track not in today's playlist; retrying.")
        return False
    if not is_playing:
        LOGGER.warning("Correct track loaded but paused; retrying.")
        return False

    LOGGER.info("Verified: playing today's devotional playlist.")
    return True


def _log_queue(sp: spotipy.Spotify, valid_uris: set[str]) -> None:
    """Log the first few upcoming queue items for diagnostics."""
    try:
        q = sp.queue()
    except (SpotifyException, AttributeError):
        return

    if not isinstance(q, dict):
        return

    current = q.get("currently_playing") or {}
    LOGGER.info("Queue now playing: %s (%s)",
                current.get("name", "?"), current.get("uri", "?"))

    upcoming = (q.get("queue") or [])[:QUEUE_LOG_COUNT]
    stale = False
    for i, item in enumerate(upcoming, 1):
        uri = item.get("uri", "")
        belongs = uri in valid_uris
        LOGGER.info("Queue %d: %s (%s) | in playlist: %s",
                    i, item.get("name", "?"), uri, belongs)
        if not belongs:
            stale = True

    if stale:
        LOGGER.warning("Queue contains items from a previous session.")


# ---------------------------------------------------------------------------
# Orchestration
# ---------------------------------------------------------------------------

def start_playlist(sp: spotipy.Spotify, device: dict[str, Any],
                   playlist_uri: str, *, prepared_tracks=None, scheduled=False,
                   before_start=None) -> None:
    """Configure the player and start today's devotional playlist."""
    device_id = device["id"]

    track_uris = prepared_tracks or _fetch_track_uris(sp, playlist_uri)
    # Transfer playback without auto-playing (prevents old song blip).
    if not scheduled and not device.get("is_active"):
        LOGGER.info("Transferring playback to %s.", _device_label(device))
        try:
            sp.transfer_playback(device_id=device_id, force_play=False)
        except SpotifyException as exc:
            raise PlaybackError(
                _friendly_error("transferring playback", exc)
            ) from exc
        time.sleep(3)

    if not scheduled:
        _configure_player(sp, device_id)

    valid = set(track_uris)

    for attempt in range(1, PLAYBACK_ATTEMPTS + 1):
        if before_start:
            before_start()
        LOGGER.info("Starting playback (attempt %d/%d).", attempt, PLAYBACK_ATTEMPTS)
        try:
            sp.start_playback(
                device_id=device_id, uris=track_uris,
                offset={"position": 0}, position_ms=0,
            )
        except SpotifyException as exc:
            raise PlaybackError(
                _friendly_error("starting playback", exc)
            ) from exc

        if scheduled and attempt == 1:
            # Start directly on the laptop: a separate transfer can resume old audio.
            try:
                _configure_player(sp, device_id, delay=0)
            except Exception:
                LOGGER.warning("Some Spotify settings could not be applied.", exc_info=True)
        time.sleep(PLAYBACK_VERIFY_WAIT)
        if _verify_playing(sp, valid, attempt, device_id if scheduled else None):
            LOGGER.info("Playback started successfully.")
            try:
                _log_queue(sp, valid)
            except Exception:
                LOGGER.warning("Queue diagnostics unavailable.", exc_info=True)
            return

    raise PlaybackError(
        f"Playback verification failed after {PLAYBACK_ATTEMPTS} attempts."
    )


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main() -> int:
    """Run the complete Spotify alarm workflow."""
    configure_logging()
    LOGGER.info("Daily devotional Spotify automation started.")

    try:
        _clear_broken_proxies()
        if "--scheduled" in sys.argv[1:]:
            from alarm import run_scheduled
            with _prevent_sleep():
                return run_scheduled(sys.modules[__name__])
        enabled, plan = read_settings()
        if not enabled:
            LOGGER.info("Daily devotional Spotify automation skipped by Firebase switch (OFF).")
            return 0

        with _prevent_sleep():
            _wake_display()

            config = load_config()
            today = datetime.now().strftime("%A").lower()
            schedule = default_schedule(PLAYLISTS_BY_DAY) if plan is None else validate_schedule(plan)
            playlist_uri = schedule["days"][today]["playlist"]
            LOGGER.info("Day: %s | Playlist: %s", today, playlist_uri)

            ensure_spotify_running()
            sp = authenticate(config)
            device = _device_with_self_healing(sp)
            start_playlist(sp, device, playlist_uri)
    except ConfigurationError as exc:
        LOGGER.error("CONFIGURATION ERROR: %s", exc)
        return 1
    except FirebaseControlError as exc:
        LOGGER.error("FIREBASE CONTROL ERROR: %s", exc)
        return 1
    except AuthenticationError as exc:
        LOGGER.error("AUTH FAILED: %s", exc)
        return 1
    except NoDeviceError as exc:
        LOGGER.error("NO DEVICE: %s", exc)
        return 1
    except PlaybackError as exc:
        LOGGER.error("PLAYBACK ERROR: %s", exc)
        return 1
    except SpotifyException as exc:
        LOGGER.error("%s", _friendly_error("communicating with Spotify", exc))
        return 1
    except Exception:
        LOGGER.exception("UNEXPECTED ERROR: Automation could not finish.")
        return 1

    LOGGER.info("Daily devotional Spotify automation finished successfully.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
