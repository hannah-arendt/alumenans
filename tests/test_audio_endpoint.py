#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Testing how audio is served to the proofreading tab.

Without Range requests the WebView downloads the whole file and can't seek:
for a two-hour recording that's the difference between a working player and
a broken one.
"""

import contextlib
import http.client
import io
import socket
import struct
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest.mock import patch


from alumenans import server
from alumenans.session import Chosen, NoStudy, Session
from alumenans.study.recording import Recording
from alumenans.server import ByteRange, Unsatisfiable


class ByteRangeTests(unittest.TestCase):
    def test_plain_range(self):
        self.assertEqual(ByteRange.parse("bytes=100-199", 1000), ByteRange(100, 199))

    def test_open_ended_range(self):
        self.assertEqual(ByteRange.parse("bytes=900-", 1000), ByteRange(900, 999))

    def test_suffix_range(self):
        self.assertEqual(ByteRange.parse("bytes=-100", 1000), ByteRange(900, 999))

    def test_range_beyond_the_file(self):
        with self.assertRaises(Unsatisfiable):
            ByteRange.parse("bytes=5000-", 1000)

    def test_range_end_is_clamped(self):
        self.assertEqual(ByteRange.parse("bytes=900-99999", 1000), ByteRange(900, 999))

    def test_unusable_headers_are_ignored(self):
        for header in (None, "", "bytes=", "items=0-10", "bytes=abc-def"):
            self.assertIsNone(ByteRange.parse(header, 1000))

    def test_the_length_counts_both_ends(self):
        self.assertEqual(ByteRange(100, 199).length, 100)

    def test_backwards_range_is_ignored(self):
        self.assertIsNone(ByteRange.parse("bytes=500-100", 1000))


class AudioEndpointTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.TemporaryDirectory(prefix="alumenans-audio-")
        cls.media = Path(cls.folder.name) / "запись.mp3"
        cls.payload = bytes(range(256)) * 64
        cls.media.write_bytes(cls.payload)
        cls.session = Session()
        cls.server = server.Server(cls.session)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f"http://127.0.0.1:{cls.server.server_port}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.folder.cleanup()

    def setUp(self):
        # The server asks the session for nothing but its recording.
        self.session.enter(Chosen(None, Recording.of([self.media])))

    def request(self, headers=None):
        request = urllib.request.Request(
            f"{self.base}/audio?session={server.SESSION_SECRET}",
            headers=headers or {},
        )
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                return response.status, dict(response.headers), response.read()
        except urllib.error.HTTPError as error:
            return error.code, dict(error.headers), error.read()

    def test_whole_file_is_served(self):
        status, headers, body = self.request()
        self.assertEqual(status, 200)
        self.assertEqual(body, self.payload)
        self.assertEqual(headers["Accept-Ranges"], "bytes")
        self.assertEqual(headers["Content-Type"], "audio/mpeg")

    def test_partial_content_matches_the_file(self):
        status, headers, body = self.request({"Range": "bytes=1000-1099"})
        self.assertEqual(status, 206)
        self.assertEqual(headers["Content-Range"], f"bytes 1000-1099/{len(self.payload)}")
        self.assertEqual(body, self.payload[1000:1100])

    def test_range_beyond_the_file_is_refused(self):
        status, headers, _ = self.request({"Range": "bytes=99999-"})
        self.assertEqual(status, 416)
        self.assertEqual(headers["Content-Range"], f"bytes */{len(self.payload)}")

    def test_nothing_is_served_when_no_recording_is_chosen(self):
        self.session.enter(NoStudy())
        status, _, _ = self.request()
        self.assertEqual(status, 404)

    def raw(self, path, headers, method="GET", body=None):
        request = urllib.request.Request(
            f"{self.base}{path}", data=body, headers=headers, method=method
        )
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                return response.status, response.read()
        except urllib.error.HTTPError as error:
            return error.code, error.read()

    def test_the_recording_needs_the_session_secret(self):
        for path, headers in (
            ("/audio", {}),
            ("/audio?session=guess", {}),
            ("/audio", {server.SESSION_HEADER: "guess"}),
        ):
            with self.subTest(path=path, headers=headers):
                status, body = self.raw(path, headers)
                self.assertEqual(status, 403)
                self.assertNotIn(self.payload[:64], body)

    def test_the_secret_also_works_as_a_header(self):
        status, body = self.raw("/audio", {server.SESSION_HEADER: server.SESSION_SECRET})
        self.assertEqual(status, 200)
        self.assertEqual(body, self.payload)

    def test_another_host_name_is_refused_even_with_the_secret(self):
        # DNS rebinding: a web page's own name pointed at 127.0.0.1.
        for host in ("evil.example:%d", "localhost:%d", "127.0.0.1"):
            with self.subTest(host=host):
                status, _ = self.raw(
                    f"/audio?session={server.SESSION_SECRET}",
                    {"Host": host % self.server.server_port if "%d" in host else host},
                )
                self.assertEqual(status, 403)

    def test_everything_but_the_page_needs_the_secret(self):
        for path in ("/page-error", "/anything"):
            with self.subTest(path=path):
                self.assertEqual(self.raw(path, {})[0], 403)

    def test_only_a_plain_file_name_of_the_frontend_is_served(self):
        self.assertIsNotNone(server.page_file("/page/main.js"))
        for address in (
            "/page/../server.py",
            "/page/..\\..\\x.css",
            "/page/C:\\Users\\name\\notes.js",
            "/page/\\\\host\\share\\x.js",
            "/page/C:main.js",
            "/page/sub/main.js",
            "/page/",
        ):
            with self.subTest(address=address):
                self.assertIsNone(server.page_file(address))

    def test_the_page_itself_loads_without_the_secret(self):
        status, body = self.raw("/?lang=ru", {})
        self.assertEqual(status, 200)
        self.assertIn(b"<html", body.lower())

    def reported(self, use):
        """Returns what the server prints about a connection that fails.
        `use` is given the connection, and makes it fail."""

        failed = threading.Event()
        standard = server.Server.handle_error

        def handle_error(*arguments):
            standard(*arguments)
            failed.set()

        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=10)
        self.addCleanup(connection.close)
        with (
            patch("alumenans.server.Server.handle_error", handle_error),
            contextlib.redirect_stderr(io.StringIO()) as printed,
        ):
            use(connection)
            self.assertTrue(failed.wait(10))
        return printed.getvalue()

    def test_a_connection_that_the_window_resets_is_not_reported(self):
        def reset(connection):
            connection.request("GET", "/")
            connection.getresponse().read()
            # With a linger time of zero, closing the socket resets the connection.
            connection.sock.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
            connection.close()

        self.assertEqual(self.reported(reset), "")

    def test_another_failure_of_a_request_is_reported(self):
        def fail(connection):
            with patch("alumenans.server.Handler.do_GET", side_effect=ValueError("a bug")):
                connection.request("GET", "/")
                with self.assertRaises(ConnectionError):
                    connection.getresponse()

        self.assertIn("ValueError: a bug", self.reported(fail))

    def test_choosing_a_recording_gives_a_fresh_token(self):
        first = Recording.of([self.media])
        second = Recording.of([self.media])
        self.assertTrue(first.token)
        self.assertNotEqual(first.token, second.token)


if __name__ == "__main__":
    unittest.main()
