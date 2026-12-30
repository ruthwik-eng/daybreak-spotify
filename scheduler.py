"""Validated, laptop-local clock schedule. Only times and flags reach PowerShell."""
from __future__ import annotations

import json
import re
import subprocess
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent
STATE = ROOT / ".alarm-state"
ONLINE_V2 = STATE / "dashboard-v2"
DAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
TIMES = ("07:00",) * 7
PREP_SECONDS = 120
LIKED_SONGS = "spotify:collection:tracks"


def default_schedule(playlists):
    return {
        "days": {day: {"enabled": True, "time": clock, "playlist": playlists[day]}
                 for day, clock in zip(DAYS, TIMES)},
        "lateMinutes": 5, "fallback": True,
    }


def validate_schedule(plan):
    if not isinstance(plan, dict) or not isinstance(plan.get("days"), dict):
        raise ValueError("Missing weekly schedule.")
    if set(plan["days"]) != set(DAYS):
        raise ValueError("Schedule must contain all seven days.")
    for day, row in plan["days"].items():
        if (not isinstance(row, dict) or set(row) != {"enabled", "time", "playlist"}
                or type(row["enabled"]) is not bool
                or not re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", str(row["time"]))
                or (row["playlist"] != LIKED_SONGS and not re.fullmatch(
                    r"spotify:playlist:[A-Za-z0-9]{22}", str(row["playlist"])))):
            raise ValueError(f"Invalid time, enabled flag or playlist for {day}.")
    if (type(plan.get("lateMinutes")) is not int or not 0 <= plan["lateMinutes"] <= 30
            or type(plan.get("fallback")) is not bool):
        raise ValueError("Invalid late-run or sound setting.")
    return {key: plan[key] for key in ("days", "lateMinutes", "fallback")}


def due_alarm(plan, now: datetime):
    """Use the target date, even when preparation or a late start crosses midnight."""
    for offset in (0, 1, -1):
        date = now.date() + timedelta(days=offset)
        day = DAYS[date.weekday()]
        row = plan["days"][day]
        target = datetime.fromisoformat(f"{date}T{row['time']}:00")
        # Zero minutes means only the scheduled minute, including startup overhead.
        if row["enabled"] and -PREP_SECONDS <= (now - target).total_seconds() < max(
                60, plan["lateMinutes"] * 60):
            return target, day
    return None


def sync_windows(plan, *, preview=False):
    """The action and task name are fixed locally, never supplied by the website."""
    rows = validate_schedule(plan)["days"]
    triggers = []
    for n, day in enumerate(DAYS):
        hour, minute = map(int, rows[day]["time"].split(":"))
        wake = n * 1440 + hour * 60 + minute - PREP_SECONDS // 60
        triggers.append({"day": (wake // 1440 + 1) % 7, "minute": wake % 1440,
                         "enabled": rows[day]["enabled"]})
    args = ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
            "-File", str(ROOT / "sync_alarm_task.ps1")]
    if preview:
        args.append("-Preview")
    result = subprocess.run(args, input=json.dumps(triggers), capture_output=True,
                            text=True, timeout=60, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if result.returncode:
        raise RuntimeError(result.stderr.strip() or "Could not apply the Windows wake timers.")
    return result.stdout.strip()


if __name__ == "__main__":
    import argparse
    import play_friday_devotional as alarm
    from firebase_control import read_settings

    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--defaults", action="store_true")
    options = parser.parse_args()
    defaults = default_schedule(alarm.PLAYLISTS_BY_DAY)
    if options.defaults:
        print(json.dumps(validate_schedule(defaults)))
    else:
        _, custom = read_settings()
        print(sync_windows(defaults if custom is None else custom, preview=not options.apply))
