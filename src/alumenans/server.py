"""The local HTTP server: the screen and the session's recording.

Listens on 127.0.0.1 only and answers only the program's own window."""

import json
import logging
import re
import secrets
import socket
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from alumenans.i18n import t
from alumenans.paths import PAGE, RESOURCES

SCREEN = PAGE / "index.html"


# What the page folder is served as, by ending. Nothing else in it is served.
PAGE_TYPES = {".js": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8"}


LOGO = RESOURCES / "ALumenans_logo.png"


log = logging.getLogger(__name__)

LIMIT = 32 * 1024 * 1024  # a sensible ceiling on the size of a transcript


AUDIO_MIME = {
    ".mp3": "audio/mpeg",
    ".m4a": "audio/mp4",
    ".mp4": "audio/mp4",
    ".wav": "audio/wav",
    ".ogg": "audio/ogg",
    ".wma": "audio/x-ms-wma",
}


AUDIO_BLOCK = 256 * 1024


def parse_byte_range(header, size):
    """Parses the Range header. Returns None if it is not applicable."""

    if not header:
        return None
    match = re.fullmatch(r"\s*bytes=(\d*)-(\d*)\s*", str(header))
    if not match or size <= 0:
        return None
    first, last = match.group(1), match.group(2)
    if not first and not last:
        return None
    if not first:
        length = min(int(last), size)
        if length <= 0:
            return None
        return size - length, size - 1
    start = int(first)
    if start >= size:
        return "unsatisfiable"
    stop = min(int(last), size - 1) if last else size - 1
    if stop < start:
        return None
    return start, stop


# The local server is reachable by every program on the machine, and by any
# web page through DNS rebinding (a site pointing its own name at 127.0.0.1).
# It serves the open interview's recording, so every request must name this
# server exactly in its Host header, and everything past the bare page must
# carry this launch's secret. The window gets the secret in its own URL;
# fetch() sends it as a header, the <audio> element in the query.
SESSION_SECRET = secrets.token_urlsafe(32)


SESSION_HEADER = "X-ALumenans-Session"


SESSION_PARAMETER = "session"


# What the window needs before it knows the secret: the page, its logo, and
# the files of the page folder (`page_file`).
PUBLIC_PATHS = frozenset({"/", "/index.html", "/ALumenans_logo.png", "/logo.png"})


def page_file(path: str) -> Path | None:
    """The file of the page folder that an address like /page/main.js names."""

    name = path.removeprefix("/page/")
    file = PAGE / name
    if path != "/page/" + name or "/" in name or file.suffix not in PAGE_TYPES or not file.is_file():
        return None
    return file


class Handler(BaseHTTPRequestHandler):
    # The player needs HTTP/1.1: without a persistent connection, seeking
    # through a long recording turns into reopening the socket on every
    # move of the slider.
    protocol_version = "HTTP/1.1"
    # But persistent connections have a downside: the browser engine opens
    # sockets in reserve and often sends nothing over them. Without a
    # timeout, every such socket ties up a server thread forever.
    timeout = 30

    def log_message(self, *args):
        pass  # don't make noise in the console

    def _allowed(self):
        """Refuses the request (and returns False) unless it comes from the window."""

        port = self.server.server_address[1]
        address = urllib.parse.urlparse(self.path)
        given = self.headers.get(SESSION_HEADER) or (
            urllib.parse.parse_qs(address.query).get(SESSION_PARAMETER, [""])[0]
        )
        if self.headers.get("Host", "") == f"127.0.0.1:{port}" and (
            address.path in PUBLIC_PATHS
            or page_file(address.path)
            or secrets.compare_digest(given.encode("utf-8"), SESSION_SECRET.encode("utf-8"))
        ):
            return True
        # The body of a refused request is never read, so the connection
        # can't be reused for another request.
        self.close_connection = True
        self._send(403, json.dumps({"error": "forbidden"}))
        return False

    def _send_audio(self, head_only=False):
        recording = self.server.session.recording()
        paths = recording.paths if recording else ()
        query = urllib.parse.urlparse(self.path).query
        try:
            relative = int(urllib.parse.parse_qs(query).get("part", ["0"])[0])
        except ValueError:
            relative = 0
        if not 0 <= relative < len(paths):
            relative = 0
        media = paths[relative] if paths else None
        if media is None or not Path(media).is_file():
            self._send(404, json.dumps({"error": t("http.no_recording")}))
            return
        media = Path(media)
        size = media.stat().st_size
        mime = AUDIO_MIME.get(media.suffix.lower(), "application/octet-stream")
        span = parse_byte_range(self.headers.get("Range"), size)

        if span == "unsatisfiable":
            self.send_response(416)
            self.send_header("Content-Range", f"bytes */{size}")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return

        start, stop = span if span else (0, size - 1)
        length = stop - start + 1
        self.send_response(206 if span else 200)
        self.send_header("Content-Type", mime)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(length))
        self.send_header("Cache-Control", "no-store")
        if span:
            self.send_header("Content-Range", f"bytes {start}-{stop}/{size}")
        self.end_headers()
        if head_only:
            return

        try:
            with media.open("rb") as source:
                source.seek(start)
                remaining = length
                while remaining > 0:
                    block = source.read(min(AUDIO_BLOCK, remaining))
                    if not block:
                        break
                    self.wfile.write(block)
                    remaining -= len(block)
        except (BrokenPipeError, ConnectionResetError, OSError):
            # Seeking cuts off the previous request — this is the player working normally.
            pass

    def do_HEAD(self):
        if not self._allowed():
            return
        if self.path.split("?", 1)[0] == "/audio":
            self._send_audio(head_only=True)
            return
        self._send(404, b"", "text/plain; charset=utf-8")

    def _send(self, code, body, mime="application/json; charset=utf-8"):
        payload = body if isinstance(body, bytes) else body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(payload)

    def do_GET(self):
        if not self._allowed():
            return
        if self.path.split("?", 1)[0] in ("/", "/index.html"):
            try:
                self._send(200, SCREEN.read_bytes(), "text/html; charset=utf-8")
            except OSError:
                self._send(500, t("http.no_screen"), "text/plain; charset=utf-8")
        elif file := page_file(self.path.split("?", 1)[0]):
            self._send(200, file.read_bytes(), PAGE_TYPES[file.suffix])
        elif self.path in ("/ALumenans_logo.png", "/logo.png"):
            try:
                self._send(200, LOGO.read_bytes(), "image/png")
            except OSError:
                self._send(404, b"", "image/png")
        elif self.path.split("?", 1)[0] == "/audio":
            self._send_audio()
        elif self.path == "/health":
            self._send(200, json.dumps({"ok": True}))
        else:
            self._send(404, json.dumps({"error": t("http.not_found")}))

    def do_POST(self):
        if not self._allowed():
            return
        if self.path == "/page-error":
            # Whatever went wrong in the window: its own errors, and replies
            # from the program that said "failed". The window has no console
            # of its own to show them in.
            length = min(int(self.headers.get("Content-Length") or 0), LIMIT)
            try:
                report = json.loads(self.rfile.read(length).decode("utf-8"))
                level = logging.WARNING if report.get("level") == "warning" else logging.ERROR
                log.log(level, "window: %s", str(report.get("message") or "")[:4000])
            except Exception:
                log.exception("%s failed", self.path)
            self._send(204, "")
            return

        self._send(404, json.dumps({"error": t("http.not_found")}))


class Server(ThreadingHTTPServer):
    """The local server of one session: the recording it gives out is the
    one the session holds, the one the person chose in this window."""

    def __init__(self, port, session):
        super().__init__(("127.0.0.1", port), Handler)
        self.session = session


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]
