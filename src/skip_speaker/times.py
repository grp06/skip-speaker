"""Time input and portable edit lists. All stored ranges use original seconds."""

import json
import math
import re
from pathlib import Path

Span = tuple[float, float]


def seconds(text: str) -> float:
    fields = text.strip().split(":")
    if not (
        1 <= len(fields) <= 3
        and re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", fields[-1])
        and all(re.fullmatch(r"[0-9]+", f) for f in fields[:-1])
    ):
        raise ValueError(f"Expected seconds, M:SS or H:MM:SS, got {text!r}")
    total = 0.0
    for i, value in enumerate(map(float, fields)):
        if not math.isfinite(value) or (i and value >= 60):
            raise ValueError(f"Invalid timestamp {text!r}")
        total = total * 60 + value
    if not math.isfinite(total):
        raise ValueError("Timestamp too large")
    return total


def interval(text: str) -> Span:
    first, sep, last = text.partition("-")
    a = seconds(first)
    b = seconds(last) if sep else a + 10
    if not 2 <= round(b - a, 9) <= 120:
        raise ValueError("Choose 2 to 120 seconds of one voice, for example --remove 1:12-1:22")
    return a, b


def validate(spans: list[Span], duration: float, gap: float) -> None:
    if not 0 <= gap <= 60:
        raise ValueError("gap_seconds must be between 0 and 60")
    if not spans:
        raise ValueError("Nothing to keep. Check the voice selection or raise --threshold.")
    previous = 0
    for i, (a, b) in enumerate(spans, 1):
        if not previous <= a < b <= duration + 0.001:
            raise ValueError(
                f"Invalid keep range {i}. Use ordered, non-overlapping times within the recording."
            )
        previous = b


def read_edits(path: Path, duration: float) -> tuple[list[Span], float]:
    data = json.loads(path.read_text(encoding="utf-8"))
    rows = data.get("keep_seconds") if isinstance(data, dict) else None
    if not isinstance(rows, list):
        raise TypeError(f"{path} needs a JSON object containing a keep_seconds list")
    gap = data.get("gap_seconds", 0.18)
    if type(gap) not in (int, float):
        raise ValueError("gap_seconds must be a number")
    spans = []
    for row in rows:
        if (
            not isinstance(row, list)
            or len(row) != 2
            or any(type(v) not in (int, float) for v in row)
        ):
            raise ValueError("Each keep_seconds entry must be a pair of numbers")
        spans.append((float(row[0]), float(row[1])))
    validate(spans, duration, gap)
    return spans, float(gap)


def write_edits(path: Path, spans: list[Span], gap: float) -> None:
    # One range per line makes small corrections and diffs readable.
    rows = ",\n    ".join(json.dumps(pair, allow_nan=False) for pair in spans)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8") as f:
        f.write('{\n  "gap_seconds": ' + str(gap) + ',\n  "keep_seconds": [\n    ')
        f.write(rows + "\n  ]\n}\n")
