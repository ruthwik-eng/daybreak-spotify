"""Prepare before the alarm, never play early and never use a different device."""
from __future__ import annotations

import json
import logging
import time
from datetime import datetime

from firebase_control import FirebaseControlError, read_settings
from health_monitor import notify, output_status, sound_alarm
from scheduler import STATE, default_schedule, due_alarm, validate_schedule

LOG = logging.getLogger("spotify_alarm")


class SkipAlarm(Exception):
    pass


class AlreadyAttempted(SkipAlarm):
    pass


def wait_until(target, lead=0):
    while (remaining := (target - datetime.now()).total_seconds() - lead) > 0:
        time.sleep(min(remaining, 2))


def settings(player):
    for attempt in range(3):
        try:
            enabled, plan = read_settings()
            if not enabled:
                raise SkipAlarm("Schedule is off.")
            if plan is None:
                return default_schedule(player.PLAYLISTS_BY_DAY)
            return validate_schedule(plan)
        except FirebaseControlError:
            if attempt == 2:
                raise
            time.sleep(2)


def confirm(player, plan, target, day):
    current = settings(player)
    if (current["days"][day] != plan["days"][day]
            or due_alarm(current, datetime.now()) != (target, day)):
        raise SkipAlarm("Time, playlist or enabled day changed, or the late window closed.")
    return current


def save_event(target, status, message):
    STATE.mkdir(exist_ok=True)
    event = {"target": target.isoformat(), "at": datetime.now().astimezone().isoformat(),
             "status": status, "message": message}
    path = STATE / (target.strftime("alarm-%Y%m%d-%H%M") + ".json")
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(event), encoding="utf-8")
    temp.replace(path)
    LOG.info("Alarm %s: %s", status, message)


def prepare(player, target, playlist):
    player._wake_display()
    player.ensure_spotify_running()
    for attempt in range(3):
        try:
            sp = player.authenticate(player.load_config(), interactive=False)
            tracks = player._fetch_track_uris(sp, playlist)
            remaining = (target - datetime.now()).total_seconds()
            device = player.wait_for_device(sp, laptop_only=True,
                                            timeout=max(5, min(70, int(remaining) - 10)))
            return sp, device, tracks
        except Exception:
            if attempt == 2 or (target - datetime.now()).total_seconds() < 12:
                raise
            LOG.warning("Spotify not ready; retrying.", exc_info=True)
            time.sleep(3)


def run_scheduled(player):
    target = datetime.now()
    try:
        plan = settings(player)
        due = due_alarm(plan, datetime.now())
        if not due:
            raise SkipAlarm("No enabled alarm in the current start window.")
        target, day = due
        playlist = plan["days"][day]["playlist"]
        LOG.info("Day: %s | Playlist: %s | Target: %s", day, playlist, target)
        STATE.mkdir(exist_ok=True)
        # Exclusive file creation also covers Windows retrying a finished task.
        marker = STATE / target.strftime("fired-%Y%m%d-%H%M")

        def claim():
            try:
                marker.touch(exist_ok=False)
            except FileExistsError:
                raise AlreadyAttempted("Already attempted this alarm.")

        if marker.exists():
            raise AlreadyAttempted("Already attempted this alarm.")
        claimed = False
        try:
            sp, _, tracks = prepare(player, target, playlist)
            save_event(target, "ready", "Playlist and laptop ready.")
            wait_until(target, lead=8)
            confirm(player, plan, target, day)
            # Recheck Connect after the preparation wait; device IDs may change.
            devices = [d for d in sp.devices().get("devices", [])
                       if d.get("id") and not d.get("is_restricted")]
            matches = player.laptop_devices(devices)
            if not matches:
                raise player.NoDeviceError("Laptop disappeared from Spotify Connect.")
            device = matches[0]

            def start_guard():
                nonlocal claimed
                wait_until(target)
                confirm(player, plan, target, day)
                if not claimed:
                    claim()
                    claimed = True

            player.start_playlist(sp, device, playlist, prepared_tracks=tracks,
                                  scheduled=True, before_start=start_guard)
        except (SkipAlarm, FirebaseControlError):
            raise
        except Exception as exc:
            LOG.exception("Spotify alarm failed.")
            wait_until(target)
            current = confirm(player, plan, target, day)
            if not claimed:
                claim()
            reason = ("Spotify needs local authorization." if isinstance(exc, player.AuthenticationError)
                      else "Spotify playback could not be verified on the laptop.")
            if current["fallback"]:
                sound_alarm()
                save_event(target, "fallback", reason + " Windows alarm sound requested.")
            else:
                save_event(target, "failed", reason + " Backup sound disabled.")
            notify(reason)
            return 0  # Already handled; do not have Windows replay the alarm.

        audio = output_status()
        if audio != "signal":
            message = f"Spotify playing; Windows audio: {audio}. Check speakers and mute."
            save_event(target, "warning", message)
            notify(message)
        else:
            save_event(target, "playing", "Spotify playing on laptop. Windows audio signal detected.")
        LOG.info("Daily devotional Spotify automation finished successfully.")
        return 0
    except SkipAlarm as exc:
        LOG.info("Skipped scheduled run: %s", exc)
        if not isinstance(exc, AlreadyAttempted):
            save_event(target, "skipped", str(exc))
        return 0
    except Exception as exc:
        LOG.exception("Alarm could not run safely.")
        message = f"Alarm failed ({type(exc).__name__}). Check spotify_alarm.log."
        notify(message)
        save_event(target, "failed", message)
        return 1
