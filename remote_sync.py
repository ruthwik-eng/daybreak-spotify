"""Upload sanitized alarm events and send opt-in failure notifications."""
from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone

from firebase_admin import get_app, messaging
from scheduler import STATE

LOG = logging.getLogger("spotify_remote_agent")


def push_notification(db, message):
    try:
        for row in db.collection("notifications").limit(10).stream(timeout=5, retry=None):
            token = (row.to_dict() or {}).get("token")
            if not token:
                continue
            try:
                messaging.send(messaging.Message(
                    notification=messaging.Notification(title="Devotional alarm", body=message),
                    token=token,
                    webpush=messaging.WebpushConfig(
                        headers={"TTL": "900"},
                        fcm_options=messaging.WebpushFCMOptions(link=f"https://{db.project}.web.app/"))),
                    app=get_app("spotify-dashboard-remote-agent"))
            except messaging.UnregisteredError:
                row.reference.delete(retry=None, timeout=4)
    except Exception:
        LOG.warning("Could not deliver a browser notification.", exc_info=True)


def publish_events(db):
    """A retry replaces the same history row; local files survive network loss."""
    for path in sorted(STATE.glob("alarm-*.json"), reverse=True)[:30]:
        event = json.loads(path.read_text(encoding="utf-8"))
        status = event["status"]
        receipt = path.with_suffix(".sent")
        if receipt.exists() and receipt.read_text(encoding="ascii") == event["at"]:
            continue
        event["at"] = datetime.fromisoformat(event["at"])
        db.collection("alarmHistory").document(path.stem).set(event, timeout=5, retry=None)
        receipt.write_text(event["at"].isoformat(), encoding="ascii")
        if (status in {"warning", "failed", "fallback"}
                and datetime.now(timezone.utc) - event["at"] < timedelta(minutes=15)):
            push_notification(db, event["message"])
