"""Public command line and machine-readable result contract."""

import argparse
import json
import math
import subprocess
import sys
import tempfile
from importlib.metadata import version
from pathlib import Path

from . import media, times
from .render import duration, render


class UsageError(ValueError):
    pass


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise UsageError(message)


def parser():
    p = Parser(
        prog="skip-speaker",
        allow_abbrev=False,
        description="Select one voice. Cut that person's turns throughout the recording.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""Examples
  skip-speaker episode.mp3                        Open the local voice picker
  skip-speaker episode.mp3 --remove 1:12-1:22    Match a voice from these ten seconds
  skip-speaker episode.mp3 --remove 1:12         Use ten seconds starting at 1:12
  skip-speaker next.mp3 --reference host.wav     Reuse a voice from another file

Choose a stretch where only the person you want to remove is speaking.
The original stays intact. Overlapping speech may be cut together.""",
    )
    p.add_argument("source", help="recording, video file, HTTPS media URL or YouTube episode")
    p.add_argument(
        "-o", "--output", type=Path, help="new MP3, M4A or WAV (default: NAME.edited.mp3)"
    )
    voice = p.add_argument_group("select the voice")
    mode = voice.add_mutually_exclusive_group()
    mode.add_argument(
        "--remove",
        metavar="START[-END]",
        help="reference time in seconds, M:SS or H:MM:SS (default length 10s)",
    )
    mode.add_argument(
        "--pick", action="store_true", help="open the local browser picker (default in a terminal)"
    )
    voice.add_argument(
        "--reference", type=Path, metavar="FILE", help="take the voice from a separate local clip"
    )
    voice.add_argument(
        "--save-reference", type=Path, metavar="WAV", help="save the chosen voice sample for reuse"
    )
    edit = p.add_argument_group("edit the recording")
    edit.add_argument("--limit", metavar="TIME", help="maximum finished length, e.g. 10:00")
    edit.add_argument(
        "--threshold",
        type=float,
        help="voice similarity from 0 to 1, lower cuts more (default 0.56)",
    )
    edit.add_argument("--gap", type=float, help="seconds of silence between cuts (default 0.18)")
    edit.add_argument(
        "--plan-only", action="store_true", help="write editable ranges and skip the audio export"
    )
    edit.add_argument(
        "--edits", type=Path, metavar="JSON", help="render saved ranges without voice analysis"
    )
    p.add_argument(
        "--json",
        action="store_true",
        help="non-interactive, one JSON result on stdout, progress on stderr",
    )
    p.add_argument("--version", action="version", version=f"%(prog)s {version('skip-speaker')}")
    return p


def fresh(path):
    if path.exists() or path.is_symlink():
        raise FileExistsError(
            f"{path} already exists. Choose a fresh name with -o or --save-reference."
        )


def selection(args, source, length):
    ref = args.reference.expanduser().resolve() if args.reference else source
    if not ref.is_file():
        raise ValueError(f"Reference file not found: {ref}")
    size = length if ref == source else duration(ref)
    if args.remove is not None:
        a, b = times.interval(args.remove)
    elif args.reference and not args.pick:
        a, b = 0, size
    else:
        from .picker import pick

        a, b = pick(ref, size)
    if not 0 <= a < b <= size + 0.001:
        raise ValueError(f"Selection must fit inside the {size:.2f}-second recording")
    if not 2 <= round(b - a, 9) <= 120:
        raise ValueError("Use --remove START-END to choose 2 to 120 seconds of solo speech")
    print(f"Matching the voice from {a:g} to {b:g} seconds.", file=sys.stderr)
    return ref, a, b


def run(args):
    if args.edits and any(
        (
            args.pick,
            args.reference,
            args.remove is not None,
            args.save_reference,
            args.plan_only,
            args.limit is not None,
            args.threshold is not None,
            args.gap is not None,
        )
    ):
        raise UsageError(
            "--edits uses the saved ranges and gap. Combine it only with the source, -o and --json."
        )
    if args.json and args.pick:
        raise UsageError("--json is non-interactive. Use --remove or --reference.")
    if not (args.edits or args.pick or args.reference or args.remove is not None) and (
        args.json or not sys.stdin.isatty()
    ):
        raise UsageError("Choose a voice with --remove 1:12-1:22, --reference FILE or --pick")
    try:
        limit = times.seconds(args.limit) if args.limit is not None else math.inf
        if args.remove is not None:
            times.interval(args.remove)
    except ValueError as exc:
        raise UsageError(str(exc)) from exc
    threshold = 0.56 if args.threshold is None else args.threshold
    gap = 0.18 if args.gap is None else args.gap
    if not 0 <= threshold <= 1 or not 0 <= gap <= 60 or limit <= 0:
        raise UsageError(
            "Use a positive limit, a threshold from 0 to 1 and a gap from 0 to 60 seconds"
        )

    if args.output:
        output = args.output.expanduser().absolute()
    elif "://" in args.source:
        output = Path.cwd() / "edited.mp3"
    else:
        original = Path(args.source).expanduser().absolute()
        output = original.with_name(original.stem + ".edited.mp3")
    if output.suffix.lower() not in (".mp3", ".m4a", ".wav"):
        raise UsageError("Choose an .mp3, .m4a or .wav output")
    edits = output.with_suffix(".edits.json")
    if args.edits:
        edits = args.edits.expanduser().absolute()
    elif not args.output and "://" not in args.source:
        edits = original.with_suffix(".edits.json")
    if not args.plan_only:
        fresh(output)
    if not args.edits:
        fresh(edits)
    saved = args.save_reference.expanduser().absolute() if args.save_reference else None
    if saved:
        if saved.suffix.lower() != ".wav" or saved.resolve() == output.resolve():
            raise UsageError("--save-reference needs a separate .wav path")
        fresh(saved)

    media.require_ffmpeg()
    selected = None
    warnings = []
    with tempfile.TemporaryDirectory(prefix="skip-speaker-") as folder:
        source = media.local_source(args.source, Path(folder)).resolve()
        length = duration(source)
        if args.edits:
            spans, gap = times.read_edits(edits, length)
        else:
            ref, a, b = selection(args, source, length)
            selected = [a, b]
            from .detect import analyze

            spans = analyze(source, length, ref, a, b - a, threshold, limit, gap, warnings=warnings)
            spans = [(round(x, 6), round(y, 6)) for x, y in spans]
            times.validate(spans, length, gap)
            times.write_edits(edits, spans, gap)
            print(f"Edit list saved to {edits}", file=sys.stderr)
            if saved:
                render(ref, saved, [(a, b)], gap=0, fade=0)
                print(f"Voice sample saved to {saved}", file=sys.stderr)
        finished = sum(y - x for x, y in spans) + gap * (len(spans) - 1)
        if not args.plan_only:
            render(source, output, spans, gap=gap)
            finished = duration(output)
    return {
        "ok": True,
        "output": None if args.plan_only else str(output),
        "edits": str(edits),
        "reference_seconds": selected,
        "saved_reference": str(saved) if saved else None,
        "source_seconds": round(length, 6),
        "output_seconds": round(finished, 6),
        "ranges": len(spans),
        "warnings": warnings,
    }


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    machine = "--json" in argv
    try:
        result = run(parser().parse_args(argv))
    except (
        KeyboardInterrupt,
        OSError,
        ValueError,
        TypeError,
        RuntimeError,
        OverflowError,
        subprocess.SubprocessError,
    ) as exc:
        status = (
            130 if isinstance(exc, KeyboardInterrupt) else 2 if isinstance(exc, UsageError) else 1
        )
        message = "Cancelled" if status == 130 else str(exc)
        if machine:
            print(json.dumps({"ok": False, "error": message}))
        else:
            print(f"skip-speaker: {message}", file=sys.stderr)
            if status == 2:
                print("Run skip-speaker --help for examples.", file=sys.stderr)
        return status
    if machine:
        print(json.dumps(result))
    elif result["output"]:
        print(f"Saved {result['output']} ({result['output_seconds']:.1f} seconds)")
    else:
        print(
            f"Planned {result['ranges']} ranges ({result['output_seconds']:.1f} seconds). "
            f'Use --edits "{result["edits"]}" to render.'
        )
    return 0
