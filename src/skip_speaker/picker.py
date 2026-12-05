"""One-use voice selection in the user's browser. All requests stay on loopback."""

import html
import json
import math
import re
import secrets
import subprocess
import sys
import tempfile
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .media import media_error


def _byte_range(header, size):
    """Return inclusive bounds for a single HTTP byte range."""
    if header is None:
        return 0, size - 1
    match = re.fullmatch(r"bytes=(\d*)-(\d*)", header)
    if not match or not any(match.groups()):
        raise ValueError
    left, right = match.groups()
    if left:
        start = int(left)
        end = min(size - 1, int(right)) if right else size - 1
    else:
        start, end = max(0, size - int(right)), size - 1
    if start > end:
        raise ValueError
    return start, end


def _selection(data, duration):
    if data == {"cancel": True} and data["cancel"] is True:
        return None
    if not isinstance(data, dict) or set(data) != {"start", "end"}:
        raise ValueError
    start, end = data["start"], data["end"]
    if not all(type(t) in (float, int) and math.isfinite(t) for t in (start, end)):
        raise ValueError
    if not (0 <= start < end <= duration and 2 <= round(end - start, 9) <= 120):
        raise ValueError
    return float(start), float(end)


class _Picker(ThreadingHTTPServer):
    def __init__(self, audio, name, duration):
        self.audio = audio
        self.duration = duration
        page = Path(__file__).with_name("picker.html").read_text(encoding="utf-8")
        self.page = (
            page.replace("@DURATION@", str(duration)).replace("@NAME@", html.escape(name)).encode()
        )
        self.prefix = "/" + secrets.token_urlsafe(32) + "/"
        self.done = threading.Event()
        self.lock = threading.Lock()
        self.result = None
        super().__init__(("127.0.0.1", 0), _Handler)
        self.origin = f"http://127.0.0.1:{self.server_port}"
        self.timeout = 0.2


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        # The URL is a temporary capability. Keep it out of request logs.
        pass

    def _headers(self, status, kind, length, **headers):
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(length))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'none'; media-src 'self'; "
            "connect-src 'self'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
            "frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
        )
        for key, value in headers.items():
            self.send_header(key, value)
        self.end_headers()

    def _allowed(self):
        return self.headers.get("Host") == self.server.origin.removeprefix("http://")

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        server = self.server
        if not self._allowed():
            self.send_error(403)
        elif self.path == server.prefix:
            self._headers(200, "text/html; charset=utf-8", len(server.page))
            if self.command != "HEAD":
                self.wfile.write(server.page)
        elif self.path == server.prefix + "audio":
            try:
                self._audio()
            except (BrokenPipeError, ConnectionResetError):
                pass  # Normal when the user seeks or pauses.
        else:
            self.send_error(404)

    def _audio(self):
        size = self.server.audio.stat().st_size
        header = self.headers.get("Range")
        try:
            first, last = _byte_range(header, size)
        except ValueError:
            self._headers(416, "audio/mpeg", 0, **{"Content-Range": f"bytes */{size}"})
            return
        headers = {"Accept-Ranges": "bytes"}
        if header:
            headers["Content-Range"] = f"bytes {first}-{last}/{size}"
        remaining = last - first + 1
        self._headers(206 if header else 200, "audio/mpeg", remaining, **headers)
        if self.command != "HEAD":
            with self.server.audio.open("rb") as src:
                src.seek(first)
                while remaining:
                    chunk = src.read(min(65536, remaining))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    remaining -= len(chunk)

    def do_POST(self):
        server = self.server
        if not self._allowed() or self.headers.get("Origin") != server.origin:
            return self.send_error(403)
        if self.path != server.prefix + "select":
            return self.send_error(404)
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if self.headers.get_content_type() != "application/json" or not 0 < size <= 512:
                raise ValueError
            result = _selection(json.loads(self.rfile.read(size)), server.duration)
        except (ValueError, OverflowError):
            return self.send_error(400)
        with server.lock:
            if server.done.is_set():
                return self.send_error(409)
            self._headers(204, "text/plain", 0)
            server.result = result
            server.done.set()


def pick(source: Path, duration: float) -> tuple[float, float]:
    """Wait for a selection or cancellation and release the temporary server."""
    if not math.isfinite(duration) or duration < 2:
        raise ValueError("Choose a recording at least two seconds long.")
    source = Path(source).resolve()
    with tempfile.TemporaryDirectory() as folder:
        audio = source
        if source.suffix.lower() != ".mp3":
            print("Preparing a local audio preview...", file=sys.stderr, flush=True)
            audio = Path(folder) / "preview.mp3"
            proc = subprocess.run(
                [
                    "ffmpeg",
                    "-nostdin",
                    "-v",
                    "error",
                    "-protocol_whitelist",
                    "file",
                    "-i",
                    str(source),
                    "-map",
                    "0:a:0",
                    "-ac",
                    "1",
                    "-ar",
                    "32000",
                    "-c:a",
                    "libmp3lame",
                    "-b:a",
                    "96k",
                    str(audio),
                ],
                check=False,
                capture_output=True,
                text=True,
                errors="replace",
            )
            if proc.returncode:
                raise RuntimeError(media_error(proc.stderr) or "Could not prepare audio preview")
        with _Picker(audio, source.name, duration) as server:
            url = server.origin + server.prefix
            print(
                f"Choose a voice in your browser at {url}\nPress Ctrl+C here to cancel.",
                file=sys.stderr,
                flush=True,
            )
            threading.Thread(target=webbrowser.open_new_tab, args=(url,), daemon=True).start()
            while not server.done.is_set():
                server.handle_request()
            if server.result is None:
                raise ValueError("Voice selection cancelled.")
            return server.result
