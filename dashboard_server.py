"""Zero-dependency dashboard server for the Spotify alarm automation."""

import http.server
import json
import os
import subprocess
import sys
import traceback
from datetime import datetime
from pathlib import Path
from typing import Any

PROJECT_DIR = Path(__file__).resolve().parent
LOG_PATH = PROJECT_DIR / "spotify_alarm.log"
SCRIPT_PATH = PROJECT_DIR / "play_friday_devotional.py"

sys.path.insert(0, str(PROJECT_DIR))
try:
    import play_friday_devotional
except ImportError:
    play_friday_devotional = None  # type: ignore[assignment]

_CREATE_NO_WINDOW = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0

# ---------------------------------------------------------------------------
# Error pattern catalogue for auto-diagnostics
# ---------------------------------------------------------------------------
_ERROR_PATTERNS: list[tuple[list[str], dict[str, Any]]] = [
    (
        ["10054", "Connection aborted", "ConnectionResetError"],
        {
            "type": "Network Drop / Connection Reset",
            "summary": "Spotify disconnected the script (WinError 10054).",
            "explanation": (
                "Internet dropped, a VPN reconnected, or your PC woke from sleep. "
                "The Spotify server closed the connection forcibly."
            ),
            "solution": "Check Internet and Network Stability",
            "steps": [
                "Verify that your internet connection is stable.",
                "If using a VPN, try disabling it or bypassing local scripts.",
                "The script will run again at its next scheduled trigger.",
            ],
        },
    ),
    (
        ["rate/request limit", "429"],
        {
            "type": "Spotify Rate Limit Exceeded",
            "summary": "Too many API requests in a short window.",
            "explanation": (
                "Spotify blocks rapid-fire requests to prevent abuse. "
                "Running the alarm multiple times in a row can trigger this."
            ),
            "solution": "Wait and Avoid Rapid Retries",
            "steps": [
                "Wait 1–2 minutes before retrying.",
                "The rate limit resets automatically.",
            ],
        },
    ),
    (
        ["NO SPOTIFY DEVICE FOUND", "No Spotify device found", "NO DEVICE"],
        {
            "type": "No Active Spotify Connect Devices",
            "summary": "Spotify desktop was not reachable by the Web API.",
            "explanation": (
                "The script launched Spotify, but the API could not detect it "
                "as a controllable device within 90 seconds."
            ),
            "solution": "Open and Log In to Spotify Desktop",
            "steps": [
                "Open your Spotify desktop app manually.",
                "Log in to the same Premium account used for authorization.",
                "Verify internet connectivity so Spotify Connect can register.",
                "Ensure Spotify is not frozen or minimized to the tray.",
            ],
        },
    ),
    (
        ["AUTH FAILED", "authorization failed"],
        {
            "type": "Spotify Authentication Expired",
            "summary": "Saved login credentials could not be refreshed.",
            "explanation": (
                "The cached token in '.spotify_cache' was invalidated. "
                "Background automation cannot re-authorize silently."
            ),
            "solution": "Re-Authorize Spotify Account",
            "steps": [
                "Delete '.spotify_cache' in your project folder.",
                "Run: .venv\\Scripts\\python.exe play_friday_devotional.py",
                "Approve permissions in the browser to generate a fresh token.",
            ],
        },
    ),
    (
        ["Playback verification failed"],
        {
            "type": "Playback Verification Failed",
            "summary": "Playlist loaded but Spotify refused to play audio.",
            "explanation": (
                "Spotify accepted the track list but stayed paused after "
                "multiple attempts."
            ),
            "solution": "Verify Premium and Audio Focus",
            "steps": [
                "A Spotify Premium subscription is required for Web API playback.",
                "Check if another app or device is holding audio lock.",
                "Ensure Spotify is not muted in the Windows Volume Mixer.",
            ],
        },
    ),
]

_FALLBACK_DIAGNOSTIC: dict[str, Any] = {
    "type": "Unexpected Error",
    "summary": "An unhandled exception occurred.",
    "explanation": "The automation failed due to an unexpected error.",
    "solution": "Review Console Output",
    "steps": [
        "Examine the run log for the exact Python traceback.",
        "Ensure all local files and virtual environments are intact.",
    ],
}


# ---------------------------------------------------------------------------
# Log parsing
# ---------------------------------------------------------------------------

def _parse_runs(log_text: str) -> list[dict[str, Any]]:
    """Parse the alarm log into a list of run records."""
    runs: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None

    for line in log_text.splitlines():
        line = line.strip()
        if not line:
            continue

        if "Daily devotional Spotify automation started." in line:
            if current:
                runs.append(current)
            ts = line.split(" | ")[0] if " | " in line else "?"
            current = {
                "timestamp": ts, "day": "?", "playlist": "?",
                "status": "IN_PROGRESS", "logs": [line], "errors": [],
            }
            continue

        if current is None:
            continue

        current["logs"].append(line)

        if "Selected day: " in line:
            current["day"] = line.split("Selected day: ", 1)[1]
        elif "skipped by Firebase switch (OFF)" in line:
            current["status"] = "SKIPPED"
        elif "Playlist: " in line:
            current["playlist"] = line.split("Playlist: ", 1)[1]
        elif "Selected playlist: " in line:
            current["playlist"] = line.split("Selected playlist: ", 1)[1]
        elif " | ERROR | " in line:
            current["status"] = "ERROR"
            current["errors"].append(line.split(" | ERROR | ", 1)[1])
        elif "Traceback" in line or "Exception" in line:
            current["status"] = "ERROR"
            current["errors"].append(line)
        elif "finished successfully." in line and current["status"] != "ERROR":
            current["status"] = "SUCCESS"

    if current:
        runs.append(current)
    return runs


def _diagnose(log_text: str) -> dict[str, Any] | None:
    """Match log text against known error patterns."""
    for markers, info in _ERROR_PATTERNS:
        if any(m in log_text for m in markers):
            return info
    return _FALLBACK_DIAGNOSTIC


# ---------------------------------------------------------------------------
# Spotify status helpers
# ---------------------------------------------------------------------------

def _is_spotify_running() -> bool:
    try:
        r = subprocess.run(["tasklist"], capture_output=True, text=True,
                           check=False, creationflags=_CREATE_NO_WINDOW)
        return "spotify.exe" in r.stdout.lower()
    except OSError:
        return False


def _get_live_status() -> dict[str, Any]:
    """Query the Spotify Web API for live player state."""
    data: dict[str, Any] = {
        "spotify_running": _is_spotify_running(),
        "spotify_client_ready": False,
        "devices": [],
        "current_playback": None,
        "error": None,
    }

    if play_friday_devotional is None:
        data["error"] = "play_friday_devotional module not importable."
        return data

    try:
        config = play_friday_devotional.load_config()
        sp = play_friday_devotional.authenticate(config)
        data["spotify_client_ready"] = True

        devices = sp.devices().get("devices", [])
        data["devices"] = [
            {k: d.get(k) for k in ("id", "name", "type", "is_active",
                                     "is_restricted", "volume_percent")}
            for d in devices
        ]

        pb = sp.current_playback()
        if pb:
            item = pb.get("item") or {}
            artists = ", ".join(
                a.get("name", "") for a in item.get("artists", [])
                if a.get("name")
            )
            data["current_playback"] = {
                "is_playing": pb.get("is_playing", False),
                "track_name": item.get("name", "Unknown"),
                "artists": artists,
                "track_uri": item.get("uri"),
                "volume_percent": pb.get("device", {}).get("volume_percent"),
                "device_name": pb.get("device", {}).get("name", "?"),
            }
    except Exception as exc:
        data["error"] = str(exc)

    return data


# ---------------------------------------------------------------------------
# HTTP handler
# ---------------------------------------------------------------------------

class DashboardHandler(http.server.BaseHTTPRequestHandler):
    """Serves the dashboard UI and REST API endpoints."""

    def log_message(self, format: str, *args: Any) -> None:
        pass  # Suppress default request logging.

    # -- Routing --

    def do_GET(self) -> None:
        origin = self.headers.get("Origin")
        expected_origin = f"http://{self.headers.get('Host', '')}"
        if self.path.startswith("/api/") and origin and origin != expected_origin:
            self.send_error(403, "Cross-origin dashboard requests are not allowed.")
            return
        routes = {
            "/": lambda: self._serve_file(PROJECT_DIR / "dashboard.html", "text/html"),
            "/firebase-control.js": lambda: self._serve_file(
                PROJECT_DIR / "firebase-control.js", "text/javascript; charset=utf-8"
            ),
            "/firebase-config.json": lambda: self._serve_file(
                PROJECT_DIR / "firebase-config.json", "application/json; charset=utf-8"
            ),
            "/api/status": self._handle_status,
            "/api/diagnostics": self._handle_diagnostics,
        }
        handler = routes.get(self.path)
        if handler:
            handler()
        else:
            self.send_error(404)

    def do_POST(self) -> None:
        origin = self.headers.get("Origin")
        if origin and origin != f"http://{self.headers.get('Host', '')}":
            self.send_error(403, "Cross-origin dashboard requests are not allowed.")
            return
        if self.path == "/api/trigger":
            self._handle_trigger()
        else:
            self.send_error(404)

    # -- Helpers --

    def _serve_file(self, path: Path, content_type: str) -> None:
        if not path.exists():
            self.send_error(404)
            return
        body = path.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_json(self, data: Any, status: int = 200) -> None:
        body = json.dumps(data).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    # -- API endpoints --

    def _handle_status(self) -> None:
        self._send_json(_get_live_status())

    def _handle_diagnostics(self) -> None:
        result: dict[str, Any] = {
            "recent_runs": [],
            "error_detected": None,
            "suggested_solution": None,
        }

        if not LOG_PATH.exists():
            self._send_json(result)
            return

        try:
            log_text = LOG_PATH.read_text(encoding="utf-8", errors="ignore")
            runs = _parse_runs(log_text)
            recent = list(reversed(runs))[:15]
            result["recent_runs"] = recent

            if recent and recent[0]["status"] == "ERROR":
                full = "\n".join(recent[0]["logs"])
                diag = _diagnose(full)
                if diag:
                    result["error_detected"] = {
                        "type": diag["type"],
                        "summary": diag["summary"],
                        "explanation": diag["explanation"],
                    }
                    result["suggested_solution"] = {
                        "title": diag["solution"],
                        "steps": diag["steps"],
                    }
        except Exception as exc:
            result["error_detected"] = {
                "type": "Dashboard Parsing Error",
                "summary": "Failed to parse log files.",
                "explanation": str(exc),
            }

        self._send_json(result)

    def _handle_trigger(self) -> None:
        try:
            python = str(PROJECT_DIR / ".venv" / "Scripts" / "python.exe")
            if not os.path.exists(python):
                python = "python"

            proc = subprocess.run(
                [python, str(SCRIPT_PATH)],
                capture_output=True, text=True, check=False,
                cwd=str(PROJECT_DIR), creationflags=_CREATE_NO_WINDOW,
            )

            log_entries: list[str] = []
            if LOG_PATH.exists():
                lines = LOG_PATH.read_text(encoding="utf-8", errors="ignore").splitlines()
                for i in range(len(lines) - 1, -1, -1):
                    if "Daily devotional Spotify automation started." in lines[i]:
                        log_entries = lines[i:]
                        break
                else:
                    log_entries = lines[-20:]

            self._send_json({
                "success": proc.returncode == 0,
                "exit_code": proc.returncode,
                "stdout": proc.stdout,
                "stderr": proc.stderr,
                "log_entries": log_entries,
            })
        except Exception as exc:
            self._send_json({
                "success": False,
                "error": str(exc),
                "traceback": traceback.format_exc(),
            }, status=500)


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def run(port: int = 8050) -> None:
    server = http.server.HTTPServer(("127.0.0.1", port), DashboardHandler)
    print(f"Spotify Alarm Dashboard running at http://localhost:{port}/")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down.")
        server.server_close()


if __name__ == "__main__":
    _port = 8050
    if len(sys.argv) > 1:
        try:
            _port = int(sys.argv[1])
        except ValueError:
            pass
    run(_port)
