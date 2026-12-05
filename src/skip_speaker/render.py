"""Stream selected audio ranges through one decoder and one encoder."""

import json
import math
import os
import subprocess
import tempfile
from pathlib import Path

import numpy as np

from .media import media_error, require_ffmpeg


def _probe(path):
    require_ffmpeg()
    p = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-protocol_whitelist",
            "file",
            "-select_streams",
            "a:0",
            "-show_entries",
            "stream=channels,sample_rate,duration:format=duration",
            "-of",
            "json",
            str(Path(path).resolve()),
        ],
        check=False,
        capture_output=True,
        text=True,
        errors="replace",
    )
    if p.returncode:
        raise RuntimeError(media_error(p.stderr) or f"Cannot read {path}")
    info = json.loads(p.stdout)
    if not info.get("streams"):
        raise RuntimeError(f"No audio in {path}")
    return info["streams"][0], info.get("format", {})


def duration(path: Path) -> float:
    stream, container = _probe(path)
    for item in (stream, container):
        if item.get("duration") not in (None, "N/A"):
            seconds = float(item["duration"])
            if math.isfinite(seconds) and seconds > 0:
                return seconds
    raise RuntimeError(f"Unknown audio duration for {path}")


def _splice(reader, writer, spans, channels, rate, gap, fade):
    # Work in integer sample frames so cuts never accumulate timing drift.
    width = channels * 4
    cursor = 0
    for index, (start, end) in enumerate(spans):
        if index:
            remaining = gap
            while remaining:
                n = min(remaining, 65536)
                writer.write(bytes(n * width))
                remaining -= n
        edge = min(fade, (end - start) // 2)
        while cursor < end:
            keep = cursor >= start
            n = min(65536, (end if keep else start) - cursor)
            data = reader.read(n * width)
            if len(data) < n * width:
                # Container durations can include a final partial codec frame.
                missing = end - cursor - len(data) // width
                if not keep or index != len(spans) - 1 or missing > rate / 10:
                    raise RuntimeError("A requested interval extends past the decoded audio")
                data = data.ljust(n * width, b"\0")
            if keep:
                if edge and (cursor < start + edge or cursor + n > end - edge):
                    frames = np.frombuffer(data, dtype="<f4").reshape(-1, channels).copy()
                    pos = np.arange(cursor, cursor + n)
                    distance = np.minimum(pos - start, end - 1 - pos)
                    gain = np.sin(np.minimum(distance / edge, 1) * np.pi / 2) ** 2
                    frames *= gain[:, None]
                    data = frames.tobytes()
                writer.write(data)
            cursor += n


def render(
    source: Path,
    destination: Path,
    spans: list[tuple[float, float]],
    gap: float = 0.18,
    fade: float = 0.015,
) -> None:
    """Keep ordered [start, end) seconds, inserting a pause between ranges."""
    source, destination = Path(source).resolve(), Path(destination)
    if destination.exists():
        raise FileExistsError(f"Output already exists: {destination}")
    codecs = {
        ".mp3": ["-c:a", "libmp3lame", "-q:a", "2"],
        ".m4a": ["-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart"],
        ".wav": ["-c:a", "pcm_s24le", "-rf64", "auto"],
    }
    suffix = destination.suffix.lower()
    if suffix not in codecs:
        raise ValueError("Choose an .mp3, .m4a or .wav output")
    if not all(math.isfinite(t) and t >= 0 for t in (gap, fade)):
        raise ValueError("Gap and fade must be finite and nonnegative")
    stream, _ = _probe(source)
    channels = min(int(stream["channels"]), 2)
    rate = int(stream["sample_rate"])
    if suffix != ".wav" and rate not in (32000, 44100, 48000):
        rate = 48000
    ranges = [(round(a * rate), round(b * rate)) for a, b in spans]
    previous = 0
    for a, b in ranges:
        if a < previous or b <= a:
            raise ValueError("Intervals must be ordered, non-overlapping and positive in length")
        previous = b
    if not ranges:
        raise ValueError("No audio selected")

    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=destination.parent) as folder:
        temp = Path(folder) / ("audio" + suffix)
        common = ["ffmpeg", "-nostdin", "-v", "error", "-xerror"]
        pcm = ["-ar", str(rate), "-ac", str(channels), "-f", "f32le"]
        decode = common + [
            "-protocol_whitelist",
            "file",
            "-i",
            str(source),
            "-map",
            "0:a:0",
            "-t",
            f"{previous / rate:.9f}",
            *pcm,
            "pipe:1",
        ]
        encode = common + [*pcm, "-i", "pipe:0", *codecs[suffix], str(temp)]
        log = Path(folder) / "errors"
        with log.open("wb") as errors:
            try:
                with (
                    subprocess.Popen(decode, stdout=subprocess.PIPE, stderr=errors) as dec,
                    subprocess.Popen(encode, stdin=subprocess.PIPE, stderr=errors) as enc,
                ):
                    _splice(
                        dec.stdout,
                        enc.stdin,
                        ranges,
                        channels,
                        rate,
                        round(gap * rate),
                        round(fade * rate),
                    )
                    enc.stdin.close()
                    while dec.stdout.read(65536):
                        pass
                if dec.returncode or enc.returncode:
                    raise RuntimeError("Audio processing failed")
            except (BrokenPipeError, RuntimeError) as exc:
                detail = media_error(log.read_text(errors="replace"))
                raise RuntimeError(f"{exc}\n{detail}".strip()) from exc
        # Publish only a completed encode. A concurrent export cannot be overwritten.
        os.link(temp, destination)
