"""Concurrency and watch checks using local Firestore and a mock Spotify client."""
from concurrent.futures import ThreadPoolExecutor
from threading import Event
import os
import uuid
from unittest.mock import Mock

from google.auth.credentials import AnonymousCredentials
from google.cloud import firestore
from google.cloud.firestore_v1.base_query import FieldFilter
from spotify_remote_agent import process_command

if os.environ.get("FIRESTORE_EMULATOR_HOST") != "127.0.0.1:18791":
    raise RuntimeError("Emulator only.")
db = firestore.Client(project="demo-spotify", credentials=AnonymousCredentials())
items = db.collection("commands")
ref = items.document(uuid.uuid4().hex)
sp = Mock()
seen = Event()


def receive(docs, changes, read_time):
    if any(doc.id == ref.id for doc in docs):
        seen.set()


watch = items.where(filter=FieldFilter("status", "==", "sent")).on_snapshot(receive)
try:
    ref.set(dict(action="next", status="sent", session="s", requestedAt=firestore.SERVER_TIMESTAMP))
    assert seen.wait(10), "Listener never received command"
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(process_command,ref,ref.id,sp,session="s") for _ in range(2)]
        for f in futures:
            f.result()
    sp.next_track.assert_called_once_with()
    assert ref.get().get("status") == "success"
    old = db.collection("automation").document("remote")
    old.set(dict(action="previous",requestId="legacy",requestedAt=firestore.SERVER_TIMESTAMP))
    process_command(old, "legacy", sp, legacy=True)
    sp.previous_track.assert_called_once_with()
    assert old.get().get("commandStatus") == "success"
    print("Local listener, duplicate claim and legacy compatibility passed.")
finally:
    watch.unsubscribe()
    db.close()
