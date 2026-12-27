"""Read the private Firebase switch before a scheduled Spotify run."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

PROJECT_DIR = Path(__file__).resolve().parent
CONFIG_PATH = PROJECT_DIR / "firebase-control.json"
LOGGER = logging.getLogger("spotify_alarm")


class FirebaseControlError(Exception):
    """Firebase control is configured but could not be checked safely."""


def cloud_documents():
    """Return the configured private collection and switch, or None for local use."""
    if not CONFIG_PATH.is_file():
        return None
    from firebase_admin import credentials, firestore, get_app, initialize_app

    config = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    project = config["project_id"]
    key = PROJECT_DIR / config["service_account_file"]
    try:
        app = get_app("spotify-automation-control")
    except ValueError:
        app = initialize_app(credentials.Certificate(str(key)), {"projectId": project},
                             name="spotify-automation-control")
    db = firestore.client(app=app)
    collection = db.collection(config.get("collection", "automation"))
    return db, collection, collection.document(config.get("document", "control"))


def read_settings() -> tuple[bool, dict[str, Any] | None]:
    """Read the switch and weekly plan at the same Firestore snapshot."""
    try:
        docs = cloud_documents()
        if docs is None:
            return True, None
        db, collection, switch = docs
        schedule = collection.document("schedule")
        rows = {s.id: s.to_dict() for s in db.get_all(
            [switch, schedule], retry=None, timeout=6
        )}
        if switch.id not in rows or schedule.id not in rows:
            raise FirebaseControlError("Incomplete Firebase settings response.")
        enabled = (rows[switch.id] or {}).get("enabled") if rows[switch.id] is not None else True
        if not isinstance(enabled, bool):
            raise FirebaseControlError("Invalid Firebase switch value.")
        return enabled, rows[schedule.id]
    except FirebaseControlError:
        raise
    except Exception as exc:
        raise FirebaseControlError(f"Could not check Firebase: {type(exc).__name__}") from exc


def is_automation_enabled() -> bool:
    return read_settings()[0]
