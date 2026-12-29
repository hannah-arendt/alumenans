"""The local HTTP server behind the window.

The window loads the page from this server, and the player streams the open
recording from it, in byte ranges so that it can seek. The page also posts
its own errors here (JavaScript exceptions, and calls to Python that could
not be delivered), to be logged. Everything else the page asks of Python
goes through `AppApi`.

The server listens on 127.0.0.1 only. A request must address it by exactly
that name and port, and every request except those for the page itself must
carry a secret that is made anew at each launch.
"""

from __future__ import annotations

import json
import logging
import re
import secrets
import sys
import urllib.parse
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from alumenans.paths import PAGE

log = logging.getLogger(__name__)

INDEX = PAGE / "index.html"
# What the page folder is served as, by ending. Nothing else in it is served.
PAGE_TYPES = {".js": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8"}

AUDIO_TYPES = {
    ".mp3": "audio/mpeg",
    ".m4a": "audio/mp4",
    ".mp4": "audio/mp4",
    ".wav": "audio/wav",
    ".ogg": "audio/ogg",
    ".wma": "audio/x-ms-wma",
}
AUDIO_BLOCK = 256 * 1024

# The local server is reachable by every program on the machine, and by any
# web page through DNS rebinding (a site pointing its own name at 127.0.0.1).
# It serves the open interview's recording, so every request must name this
# server exactly in its Host header, and everything past the page itself must
# carry this launch's secret. The window gets the secret in its own URL;
# fetch() sends it as a header, the <audio> element in the query.
SESSION_SECRET = secrets.token_urlsafe(32)
SESSION_HEADER = "X-ALumenans-Session"
SESSION_PARAMETER = "session"


def page_file(path: str) -> Path | None:
    """Returns the frontend file that an address like `/page/main.js` names,
    or None if the address names no such file.

    Only a plain file name is accepted. Anything that could lead out of the
    frontend's folder is refused: a slash, a backslash, or a colon, which
    on Windows starts a drive or a network share."""

    name = path.removeprefix("/page/")
    if path != "/page/" + name or not re.fullmatch(r"[\w.-]+", name, re.ASCII):
        return None
    file = PAGE / name
    if file.suffix not in PAGE_TYPES or not file.is_file():
        return None
    return file


class Unsatisfiable(Exception):
    """The range asked for starts past the end of the file."""


@dataclass(frozen=True)
class ByteRange:
    """A range of bytes in a file, from `start` to `stop` inclusive.

    It is parsed from the standard HTTP `Range` header, which has three
    forms: `bytes=100-199`, `bytes=900-` (from byte 900 to the end) and
    `bytes=-100` (the last 100 bytes). A header with several ranges is not
    supported."""

    start: int
    stop: int

    @classmethod
    def parse(cls, header: str | None, size: int) -> ByteRange | None:
        """Parses a `Range` header for a file that is `size` bytes long.

        Returns None if the header is missing or malformed; the caller
        should then send the whole file. Raises `Unsatisfiable` if the
        range starts past the end of the file."""

        match = re.fullmatch(r"\s*bytes=(\d*)-(\d*)\s*", header or "")
        if not match or size <= 0:
            return None
        first, last = match.groups()
        if not first and not last:
            return None
        if not first:
            length = min(int(last), size)
            return cls(size - length, size - 1) if length else None
        start = int(first)
        if start >= size:
            raise Unsatisfiable
        stop = min(int(last), size - 1) if last else size - 1
        return cls(start, stop) if stop >= start else None

    @property
    def length(self) -> int:
        return self.stop - self.start + 1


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
        pass  # the standard handler writes a line to stderr for every request

    def do_GET(self):
        address = urllib.parse.urlparse(self.path)
        if not self._allowed(address):
            return
        if address.path == "/":
            self._send(200, INDEX.read_bytes(), "text/html; charset=utf-8")
        elif file := page_file(address.path):
            self._send(200, file.read_bytes(), PAGE_TYPES[file.suffix])
        elif address.path == "/audio":
            self._send_audio(address)
        else:
            self._send(404)

    def do_POST(self):
        address = urllib.parse.urlparse(self.path)
        if not self._allowed(address):
            return
        if address.path != "/page-error":
            self._refuse(404)
            return
        # The page posts two kinds of error here: an uncaught JavaScript
        # exception, and a call to `AppApi` that pywebview failed to deliver.
        # The window has no console to show them in. The report comes over
        # HTTP because `AppApi` may be the thing that is broken.
        try:
            report = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)))
            log.error("window: %s", str(report.get("message") or "")[:4000])
        except Exception:
            log.exception("%s failed", self.path)
        self._send(204)

    def _allowed(self, address) -> bool:
        """Refuses the request (and returns False) unless it comes from the window."""

        given = self.headers.get(SESSION_HEADER) or (
            urllib.parse.parse_qs(address.query).get(SESSION_PARAMETER, [""])[0]
        )
        if self.headers.get("Host", "") == f"127.0.0.1:{self.server.server_port}" and (
            # What the window needs before it knows the secret.
            address.path == "/"
            or page_file(address.path)
            or secrets.compare_digest(given.encode("utf-8"), SESSION_SECRET.encode("utf-8"))
        ):
            return True
        self._refuse(403)
        return False

    def _refuse(self, code):
        # The body of a refused request is never read, so the connection
        # can't be reused for another request.
        self.close_connection = True
        self._send(code)

    def _send(self, code, body=b"", mime="application/octet-stream"):
        self.send_response(code)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _send_audio(self, address):
        """Sends one file of the recording that is open in the session.

        The `part` parameter of the address selects the file (a recording
        can consist of several); the default is the first. If the request
        has a `Range` header, only that range of bytes is sent."""

        recording = self.server.session.recording()
        paths = recording.paths if recording else ()
        try:
            part = int(urllib.parse.parse_qs(address.query).get("part", ["0"])[0])
        except ValueError:
            part = 0
        if not 0 <= part < len(paths):
            part = 0
        media = Path(paths[part]) if paths else None
        if media is None or not media.is_file():
            self._send(404)
            return
        size = media.stat().st_size
        try:
            asked = ByteRange.parse(self.headers.get("Range"), size)
        except Unsatisfiable:
            self.send_response(416)
            self.send_header("Content-Range", f"bytes */{size}")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return

        sent = asked or ByteRange(0, size - 1)
        self.send_response(206 if asked else 200)
        self.send_header("Content-Type", AUDIO_TYPES.get(media.suffix.lower(), "application/octet-stream"))
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(sent.length))
        self.send_header("Cache-Control", "no-store")
        if asked:
            self.send_header("Content-Range", f"bytes {sent.start}-{sent.stop}/{size}")
        self.end_headers()

        try:
            with media.open("rb") as source:
                source.seek(sent.start)
                remaining = sent.length
                while remaining > 0:
                    block = source.read(min(AUDIO_BLOCK, remaining))
                    if not block:
                        break
                    self.wfile.write(block)
                    remaining -= len(block)
        except OSError:
            # Seeking cuts off the previous request: the player working normally.
            pass


class Server(ThreadingHTTPServer):
    """The local server of one session: the recording it gives out is the
    one the session holds, the one the person chose in this window."""

    def __init__(self, session):
        # Port 0: the system picks a free one, and `server_port` says which.
        super().__init__(("127.0.0.1", 0), Handler)
        self.session = session

    def handle_error(self, request, client_address):
        """Reports the exception that ended a connection, unless the
        exception says that the other side closed the connection.

        The web engine closes connections all the time. To seek, the player
        closes the connection that it is reading audio from and opens
        another one, and the engine also closes connections that it opened
        in reserve. The thread of such a connection then fails when it reads
        the next request. Nothing is wrong, and nothing was lost."""

        if not isinstance(sys.exception(), ConnectionError):
            super().handle_error(request, client_address)
