"""Acquire one recording and cache verified analysis files."""

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
from http.client import HTTPException
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

import numpy as np

ROOT = Path(__file__).resolve().parent
RATE = 16000


def require_ffmpeg():
    missing = [name for name in ("ffmpeg", "ffprobe") if not shutil.which(name)]
    if missing:
        raise RuntimeError(
            f"Missing {', '.join(missing)}. Install FFmpeg and put both tools on PATH "
            "(brew install ffmpeg on macOS, apt install ffmpeg on Debian or Ubuntu)."
        )


def media_error(detail):
    """Keep decoder diagnostics useful without printing embedded signed URLs."""
    return re.sub(r"(?i)\b(?:https?|ftp)://\S+", "[URL]", detail.strip())


class _HTTPSRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if urlsplit(newurl).scheme != "https":
            raise ValueError("Refusing a download redirected outside HTTPS.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def download(url, path):
    # Signed media URLs can contain secrets. Never echo the URL or raw network errors.
    if urlsplit(url).scheme != "https":
        raise ValueError("Downloads require HTTPS.")
    try:
        request = Request(url, headers={"User-Agent": "skip-speaker"})
        with build_opener(_HTTPSRedirect()).open(request, timeout=60) as response:
            with path.open("xb") as dst:
                shutil.copyfileobj(response, dst)
                size = dst.tell()
            expected = response.headers.get("Content-Length")
            if not size or (expected is not None and size != int(expected)):
                raise RuntimeError("Incomplete download. Try again or use a local recording.")
    except HTTPError as exc:
        raise RuntimeError(
            f"Download failed (HTTP {exc.code}). Check the link and access."
        ) from None
    except (OSError, HTTPException, ValueError):
        raise RuntimeError(
            "Download failed. Check the HTTPS link, network and available disk space."
        ) from None


def checked(path, digest):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest() == digest


def cache_dir():
    base = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
    return Path(os.environ.get("SKIP_SPEAKER_CACHE") or base / "skip-speaker").expanduser()


def weights():
    cache = cache_dir()
    cache.mkdir(parents=True, exist_ok=True)
    paths = {}
    for key, spec in json.loads((ROOT / "weights.json").read_text()).items():
        target = cache / (key + ".onnx")
        paths[key] = str(target)
        digest = spec.get("file_sha256", spec["sha256"])
        if target.is_file() and checked(target, digest):
            continue
        print(f"Downloading {key} for local processing...", file=sys.stderr, flush=True)
        with tempfile.TemporaryDirectory(dir=cache) as folder:
            data = Path(folder) / "download"
            download(spec["url"], data)
            if not checked(data, spec["sha256"]):
                raise ValueError(f"Unexpected checksum for {key}")
            if "member" in spec:
                with tarfile.open(data) as archive, archive.extractfile(spec["member"]) as src:
                    data = Path(folder) / "weights"
                    with data.open("wb") as dst:
                        shutil.copyfileobj(src, dst)
                if not checked(data, digest):
                    raise ValueError(f"Unexpected extracted checksum for {key}")
            data.replace(target)
    return paths


def _youtube_id(url):
    # Pass only the video ID to the downloader. Ignore playlist and tracking parameters.
    parts = url.path.strip("/").split("/")
    if url.hostname == "youtu.be":
        video = parts[0]
    elif parts == ["watch"]:
        video = parse_qs(url.query).get("v", [""])[0]
    elif len(parts) == 2 and parts[0] in {"live", "embed", "shorts"}:
        video = parts[1]
    else:
        video = ""
    if not re.fullmatch(r"[A-Za-z0-9_-]{11}", video):
        raise ValueError("Use a single YouTube episode link. A watch link can include a playlist.")
    return video


def local_source(value: str, folder: Path) -> Path:
    if "://" not in value:
        path = Path(value).expanduser().resolve()
        if not path.is_file():
            raise ValueError(f"No local recording at {path}")
        return path
    try:
        url = urlsplit(value)
        host = url.hostname or ""
    except ValueError:
        raise ValueError("Invalid recording URL. Use a direct HTTPS link.") from None
    if url.scheme != "https" or not host:
        raise ValueError("Use a local recording or an HTTPS link.")
    path = folder / "episode"
    if host in ("youtube.com", "youtu.be", "www.youtube-nocookie.com") or host.endswith(
        ".youtube.com"
    ):
        video = _youtube_id(url)
        print("Downloading one YouTube episode...", file=sys.stderr, flush=True)
        result = subprocess.run(
            [
                sys.executable,
                "-m",
                "yt_dlp",
                "--ignore-config",
                "--no-playlist",
                "--no-progress",
                "-f",
                "bestaudio/best",
                "-o",
                "episode",
                "--",
                f"https://www.youtube.com/watch?v={video}",
            ],
            check=False,
            cwd=folder,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        if result.returncode or not path.is_file():
            raise RuntimeError(
                "YouTube download failed. Try updating yt-dlp and installing Deno, "
                "or use a local recording or a direct podcast audio link."
            )
    else:
        print("Downloading the recording...", file=sys.stderr, flush=True)
        download(value, path)
    return path


def samples(path, start, length):
    """Decode only this analysis window. The renderer reads the original separately."""
    result = subprocess.run(
        [
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-ss",
            f"{start:.6f}",
            "-protocol_whitelist",
            "file",
            "-i",
            str(Path(path).resolve()),
            "-t",
            f"{length:.6f}",
            "-map",
            "0:a:0",
            "-ac",
            "1",
            "-ar",
            str(RATE),
            "-f",
            "f32le",
            "-",
        ],
        check=False,
        capture_output=True,
    )
    if result.returncode:
        raise RuntimeError(
            media_error(result.stderr.decode(errors="replace")) or "Could not decode the recording."
        )
    return np.frombuffer(result.stdout, dtype="<f4")
