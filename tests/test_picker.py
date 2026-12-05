import http.client
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit

from skip_speaker.picker import _byte_range, _Picker, _selection, pick


class InputTests(unittest.TestCase):
    def test_ranges(self):
        self.assertEqual(_byte_range(None, 12), (0, 11))
        self.assertEqual(_byte_range("bytes=1-3", 12), (1, 3))
        self.assertEqual(_byte_range("bytes=10-50", 12), (10, 11))
        self.assertEqual(_byte_range("bytes=0-", 12), (0, 11))
        self.assertEqual(_byte_range("bytes=-5", 12), (7, 11))
        for value in ("bytes=-", "bytes=12-", "bytes=5-1", "bytes=-0", "bytes=1-2,4-6"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                _byte_range(value, 12)

    def test_selection(self):
        self.assertEqual(_selection({"start": 3.2, "end": 5.2}, 10), (3.2, 5.2))
        self.assertIsNone(_selection({"cancel": True}, 10))
        for start, end in [
            (-1, 8),
            (0, 11),
            (2, 3),
            (3, 2),
            (True, 5),
            ("0", 4),
            (0, float("nan")),
        ]:
            with self.subTest(start=start, end=end), self.assertRaises(ValueError):
                _selection({"start": start, "end": end}, 10)
        with self.assertRaises(ValueError):
            _selection({"start": 0, "end": 121}, 300)


class LocalServerTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "example.mp3"
        self.path.write_bytes(b"sample audio")
        try:
            self.server = _Picker(self.path, "a<b.mp3", 35)
        except PermissionError:
            self.skipTest("This environment blocks loopback sockets")
        self.addCleanup(self.server.server_close)
        thread = threading.Thread(target=self.server.serve_forever, args=(0.02,), daemon=True)
        thread.start()
        self.addCleanup(self.server.shutdown)

    def request(self, path, method="GET", data=None, **headers):
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=2)
        try:
            conn.request(method, path, data, headers)
            response = conn.getresponse()
            return response.status, response.headers, response.read()
        finally:
            conn.close()

    def test_only_private_path_serves_page_and_seekable_audio(self):
        prefix = self.server.prefix
        self.assertEqual(self.request("/")[0], 404)
        self.assertEqual(self.request(prefix, Host="example.org")[0], 403)
        status, headers, body = self.request(prefix)
        self.assertEqual(status, 200)
        self.assertIn(b"a&lt;b.mp3", body)
        self.assertEqual(headers["Referrer-Policy"], "no-referrer")
        status, headers, body = self.request(prefix + "audio", Range="bytes=7-")
        self.assertEqual((status, body), (206, b"audio"))
        self.assertEqual(headers["Content-Range"], "bytes 7-11/12")
        self.assertEqual(self.request(prefix + "audio", Range="bytes=30-")[0], 416)
        self.assertEqual(self.request(prefix + "audio", "HEAD")[2], b"")

    def test_submission_requires_same_origin_and_valid_range(self):
        path = self.server.prefix + "select"
        headers = {"Content-Type": "application/json", "Origin": self.server.origin}
        body = json.dumps({"start": 12, "end": 22})
        self.assertEqual(self.request(path, "POST", body, Origin="https://example.org")[0], 403)
        self.assertEqual(self.request(path, "POST", "{}", **headers)[0], 400)
        self.assertFalse(self.server.done.is_set())
        self.assertEqual(self.request(path, "POST", body, **headers)[0], 204)
        self.assertTrue(self.server.done.wait(1))
        self.assertEqual(self.server.result, (12, 22))
        self.assertEqual(self.request(path, "POST", body, **headers)[0], 409)

    def test_cancel_releases_picker(self):
        def cancel(url):
            parsed = urlsplit(url)
            client = http.client.HTTPConnection(parsed.netloc, timeout=2)
            client.request(
                "POST",
                parsed.path + "select",
                '{"cancel":true}',
                {"Content-Type": "application/json", "Origin": "http://" + parsed.netloc},
            )
            client.getresponse().read()
            client.close()

        with (
            patch("webbrowser.open_new_tab", cancel),
            patch("sys.stderr"),
            self.assertRaisesRegex(ValueError, "cancelled"),
        ):
            pick(self.path, 35)
