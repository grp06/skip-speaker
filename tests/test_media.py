import hashlib
import io
import json
import os
import subprocess
import sys
import tarfile
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request

from skip_speaker import media


class MediaTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def test_cache_override_and_default(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(media.cache_dir(), Path.home() / ".cache" / "skip-speaker")
            os.environ["XDG_CACHE_HOME"] = str(self.root)
            self.assertEqual(media.cache_dir(), self.root / "skip-speaker")
            os.environ["SKIP_SPEAKER_CACHE"] = str(self.root / "custom")
            self.assertEqual(media.cache_dir(), self.root / "custom")

    def test_extracted_cache_is_verified_and_repaired(self):
        raw = b"example"
        archive = io.BytesIO()
        with tarfile.open(fileobj=archive, mode="w:bz2") as tar:
            info = tarfile.TarInfo("folder/item")
            info.size = len(raw)
            tar.addfile(info, io.BytesIO(raw))
        data = archive.getvalue()
        spec = {
            "url": "https://example.org/file",
            "sha256": hashlib.sha256(data).hexdigest(),
            "member": info.name,
            "file_sha256": hashlib.sha256(raw).hexdigest(),
        }
        (self.root / "weights.json").write_text(json.dumps({"example": spec}))
        with (
            patch.object(media, "ROOT", self.root),
            patch.object(media, "cache_dir", return_value=self.root / "cache"),
            patch.object(
                media, "download", side_effect=lambda _, path: path.write_bytes(data)
            ) as fetch,
            redirect_stdout(io.StringIO()) as stdout,
            redirect_stderr(io.StringIO()),
        ):
            target = Path(media.weights()["example"])
            self.assertEqual(target.read_bytes(), raw)
            media.weights()
            fetch.assert_called_once()
            target.write_bytes(b"corrupted")
            media.weights()
            self.assertEqual(fetch.call_count, 2)
            self.assertEqual(target.read_bytes(), raw)
            target.unlink()
            fetch.side_effect = lambda _, path: path.write_bytes(b"unexpected content")
            with self.assertRaisesRegex(ValueError, "checksum"):
                media.weights()
            self.assertFalse(target.exists())
            self.assertEqual(stdout.getvalue(), "")

    def test_youtube_uses_one_episode_and_the_current_environment(self):
        def run(cmd, cwd, **kwargs):
            self.assertEqual(cmd[:3], [sys.executable, "-m", "yt_dlp"])
            self.assertIn("--no-playlist", cmd)
            self.assertEqual(cmd[-1], "https://www.youtube.com/watch?v=abcdefghijk")
            self.assertEqual(kwargs["stdout"], subprocess.DEVNULL)
            (cwd / "episode").write_bytes(b"audio")
            return subprocess.CompletedProcess(cmd, 0)

        with patch.object(media.subprocess, "run", side_effect=run), redirect_stderr(io.StringIO()):
            for url in (
                "https://www.youtube.com/watch?v=abcdefghijk&list=ignore",
                "https://youtu.be/abcdefghijk?si=ignore",
            ):
                self.assertEqual(media.local_source(url, self.root).read_bytes(), b"audio")

    def test_rejects_playlist_only_and_non_https(self):
        for url in (
            "https://youtube.com/playlist?list=abc",
            "https://youtube.com/@channel",
            "http://example.org/audio",
            "file:///tmp/recording",
        ):
            with self.assertRaises(ValueError):
                media.local_source(url, self.root)
        with self.assertRaises(ValueError):
            media._HTTPSRedirect().redirect_request(
                Request("https://example.org"), None, 302, "", {}, "http://example.org/redirect"
            )

    def test_download_errors_do_not_echo_signed_url(self):
        url = "https://example.org/media?token=private"
        with patch.object(media, "build_opener") as opener, redirect_stderr(io.StringIO()) as err:
            opener.return_value.open.side_effect = HTTPError(url, 403, url, {}, None)
            with self.assertRaisesRegex(RuntimeError, "HTTP 403") as error:
                media.local_source(url, self.root)
            self.assertNotIn("private", str(error.exception) + err.getvalue())
        self.assertNotIn("private", media.media_error(f"Decoder could not open {url}"))

    def test_local_paths_and_install_hint(self):
        path = self.root / "my audio"
        path.touch()
        self.assertEqual(media.local_source(str(path), self.root), path.resolve())
        with (
            patch.object(media.shutil, "which", return_value=None),
            self.assertRaisesRegex(RuntimeError, "Install FFmpeg"),
        ):
            media.require_ffmpeg()
