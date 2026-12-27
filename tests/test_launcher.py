"""Check the Windows log lock without starting Spotify or the real alarm."""
import os
import shutil
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(os.name == "nt", "Windows file sharing")
class LauncherTests(unittest.TestCase):
    def test_agent_import_leaves_batch_log_writable(self):
        # Simulate pythonw in a separate interpreter. Use an isolated log path.
        code = r"""
import os, pathlib, subprocess, sys
original = pathlib.Path.resolve
def resolve(path, *args, **kwargs):
    if path.name == 'play_friday_devotional.py':
        return pathlib.Path.cwd() / path.name
    return original(path, *args, **kwargs)
sys.path.insert(0,sys.argv[1])
sys.executable = str(pathlib.Path(sys.executable).with_name('pythonw.exe'))
pathlib.Path.resolve = resolve
try:
    import spotify_remote_agent
finally:
    pathlib.Path.resolve = original
assert spotify_remote_agent.alarm.RUN_LOG_PATH == pathlib.Path.cwd() / 'run.log'
subprocess.run(['cmd.exe','/d','/c','echo marker >> run.log'],check=True)
assert 'marker' in pathlib.Path('run.log').read_text()
"""
        with tempfile.TemporaryDirectory() as cwd:
            shutil.copyfile(ROOT / "playlists.json.example", Path(cwd) / "playlists.json.example")
            subprocess.run([sys.executable, "-B", "-c", code, str(ROOT)],
                           cwd=cwd, check=True, timeout=20)
