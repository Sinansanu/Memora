from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import webbrowser
from http import HTTPStatus
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


ROOT = Path(__file__).resolve().parent
LIKES_PATH = ROOT / "likes.json"
HOST = "127.0.0.1"
PORT = 8787
APP_URL = f"http://{HOST}:{PORT}/index.html"
AUTO_OPEN_BROWSER = os.environ.get("GALLERY_NO_OPEN") != "1"
HEARTBEAT_TIMEOUT_SECONDS = 18
STARTUP_TIMEOUT_SECONDS = 90
CLOSE_GRACE_SECONDS = 4

last_heartbeat: float | None = None
server_started_at = time.monotonic()
heartbeat_lock = threading.Lock()


def read_likes() -> list[str]:
    if not LIKES_PATH.exists():
        write_likes([])
        return []

    try:
        data = json.loads(LIKES_PATH.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        data = []

    if not isinstance(data, list):
        return []

    return sorted({item for item in data if isinstance(item, str)}, key=str.lower)


def write_likes(likes: list[str]) -> None:
    cleaned_likes = sorted({item for item in likes if isinstance(item, str)}, key=str.lower)
    payload = json.dumps(cleaned_likes, ensure_ascii=False, indent=2) + "\n"

    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=ROOT, delete=False) as handle:
        handle.write(payload)
        temporary_name = handle.name

    os.replace(temporary_name, LIKES_PATH)


class GalleryRequestHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=ROOT, **kwargs)

    def end_headers(self) -> None:
        self.send_header("Cache-Control", "no-store" if self.path.startswith("/likes") else "no-cache")
        super().end_headers()

    def do_GET(self) -> None:
        if self.path.split("?", 1)[0] == "/likes":
            self.send_json(read_likes())
            return
        super().do_GET()

    def do_POST(self) -> None:
        path = self.path.split("?", 1)[0]
        if path == "/app/heartbeat":
            mark_heartbeat()
            self.send_json({"ok": True})
            return

        if path == "/app/closed":
            mark_page_closed()
            self.send_json({"ok": True})
            return

        if path != "/likes":
            self.send_error(HTTPStatus.NOT_FOUND)
            return

        try:
            content_length = int(self.headers.get("Content-Length", "0"))
            raw_body = self.rfile.read(content_length)
            data = json.loads(raw_body.decode("utf-8") or "[]")
        except (ValueError, json.JSONDecodeError, UnicodeDecodeError):
            self.send_error(HTTPStatus.BAD_REQUEST, "Invalid JSON")
            return

        if not isinstance(data, list) or not all(isinstance(item, str) for item in data):
            self.send_error(HTTPStatus.BAD_REQUEST, "Expected a JSON array of file paths")
            return

        write_likes(data)
        self.send_json(read_likes())

    def log_message(self, format: str, *args: object) -> None:
        if self.path.startswith("/app/heartbeat"):
            return
        super().log_message(format, *args)

    def send_json(self, data: object) -> None:
        payload = json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8")
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


def mark_heartbeat() -> None:
    global last_heartbeat
    with heartbeat_lock:
        last_heartbeat = time.monotonic()


def mark_page_closed() -> None:
    global last_heartbeat
    with heartbeat_lock:
        last_heartbeat = time.monotonic() - HEARTBEAT_TIMEOUT_SECONDS + CLOSE_GRACE_SECONDS


def generate_gallery() -> None:
    subprocess.run([sys.executable, str(ROOT / "gen.py")], cwd=ROOT, check=True)


def open_gallery() -> None:
    webbrowser.open(APP_URL)


def monitor_browser_session(server: ThreadingHTTPServer) -> None:
    while True:
        time.sleep(2)
        now = time.monotonic()

        with heartbeat_lock:
            heartbeat = last_heartbeat

        if heartbeat is None:
            if now - server_started_at > STARTUP_TIMEOUT_SECONDS:
                print("No browser session connected. Shutting down gallery server.")
                server.shutdown()
                return
            continue

        if now - heartbeat > HEARTBEAT_TIMEOUT_SECONDS:
            print("Gallery tab closed or inactive. Shutting down gallery server.")
            server.shutdown()
            return


class GalleryServer(ThreadingHTTPServer):
    allow_reuse_address = True


def main() -> None:
    generate_gallery()

    LIKES_PATH.touch(exist_ok=True)
    if not LIKES_PATH.read_text(encoding="utf-8").strip():
        write_likes([])

    server = GalleryServer((HOST, PORT), GalleryRequestHandler)
    threading.Thread(target=monitor_browser_session, args=(server,), daemon=True).start()
    if AUTO_OPEN_BROWSER:
        threading.Timer(0.6, open_gallery).start()

    print(f"Serving Media Gallery at {APP_URL}")
    print("The server shuts down automatically after the gallery tab is closed.")
    print("Use Ctrl+C to stop manually.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("Stopping gallery server.")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
