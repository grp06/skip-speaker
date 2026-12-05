import contextlib
import io
import json
import subprocess
import sys
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

from skip_speaker import cli, times
from skip_speaker.render import duration


class TimeTests(unittest.TestCase):
    def test_human_times(self):
        self.assertEqual(times.interval("1:12"), (72, 82))
        self.assertEqual(times.interval("72-1:22.5"), (72, 82.5))
        self.assertEqual(times.interval("1:03:22-1:03:32"), (3802, 3812))
        self.assertEqual(times.seconds("70:10"), 4210)
        for text in ("", "-1", "1:60", "1:60:00", "0-1", "20-10", "0-121", "nan", "1e3", "0-1-2"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                times.interval(text)

    def test_bad_edit_lists(self):
        for spans in ([], [(10, 11)], [(1, 4), (2, 5)], [(-1, 1)], [(1, float("nan"))]):
            with self.subTest(spans=spans), self.assertRaises(ValueError):
                times.validate(spans, 10, 0.18)


class CommandTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.src = self.root / "two voices.wav"
        with wave.open(str(self.src), "wb") as wav:
            wav.setparams((1, 2, 16000, 0, "NONE", ""))
            wav.writeframes(bytes(12 * 32000))

    def invoke(self, *args, status=0):
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            rc = cli.main([str(self.src), "--json", *map(str, args)])
        self.assertEqual(rc, status, (stdout.getvalue(), stderr.getvalue()))
        result = json.loads(stdout.getvalue())
        self.assertEqual(result["ok"], status == 0)
        return result

    def test_noninteractive_errors_are_json(self):
        self.invoke(status=2)
        self.invoke("--pick", status=2)
        self.invoke("--remove", "5-4", status=2)
        self.invoke("--remove", "4-14", status=1)
        self.invoke("--unknown", status=2)
        self.invoke("--remove", "0", "--limit", "0", status=2)
        self.assertEqual(list(self.root.iterdir()), [self.src])

    @patch("skip_speaker.detect.analyze", return_value=[(0, 1), (11, 12)])
    def test_plan_save_reference_and_replay(self, analyze):
        saved = self.root / "voice.wav"
        plan = self.invoke(
            "--remove", "1-11", "--plan-only", "--save-reference", saved, "--gap", "0.25"
        )
        self.assertIsNone(plan["output"])
        self.assertEqual(plan["reference_seconds"], [1, 11])
        self.assertEqual(duration(saved), 10)
        self.assertFalse((self.root / "two voices.edited.mp3").exists())
        analyze.assert_called_once()
        self.assertEqual(analyze.call_args.args[2:5], (self.src, 1, 10))
        out = self.root / "final.wav"
        done = self.invoke("--edits", plan["edits"], "-o", out)
        self.assertEqual(done["output_seconds"], 2.25)
        self.assertEqual(duration(out), 2.25)
        self.assertEqual(done["edits"], plan["edits"])
        self.invoke("--edits", plan["edits"], "-o", out, status=1)
        analyze.assert_called_once()

    @patch("skip_speaker.detect.analyze", return_value=[(2, 5)])
    def test_external_reference_and_limit(self, analyze):
        clip = self.root / "voice.wav"
        clip.write_bytes(self.src.read_bytes())
        result = self.invoke("--reference", clip, "--limit", "0:03")
        self.assertEqual(result["output"], str(self.root / "two voices.edited.mp3"))
        self.assertEqual(analyze.call_args.args[2:7], (clip, 0, 12, 0.56, 3))
        self.assertAlmostEqual(result["output_seconds"], 3, delta=0.1)
        self.invoke("--reference", clip, status=1)

    @patch("skip_speaker.detect.analyze", return_value=[(0, 1)])
    @patch("skip_speaker.picker.pick", return_value=(1.25, 11.25))
    def test_terminal_opens_picker(self, pick, analyze):
        with (
            patch.object(sys.stdin, "isatty", return_value=True),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            self.assertEqual(cli.main([str(self.src), "--plan-only"]), 0)
        pick.assert_called_once_with(self.src, 12)
        self.assertEqual(analyze.call_args.args[3:5], (1.25, 10))

    def test_replay_works_in_a_fresh_process_without_weights(self):
        edits = self.root / "keep.json"
        edits.write_text('{"gap_seconds":0,"keep_seconds":[[0,1],[3,4]]}')
        proc = subprocess.run(
            [sys.executable, "-m", "skip_speaker", str(self.src), "--edits", str(edits), "--json"],
            cwd=self.root,
            check=False,
            capture_output=True,
            text=True,
            timeout=20,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertAlmostEqual(json.loads(proc.stdout)["output_seconds"], 2, delta=0.1)

    def test_invalid_edits_do_not_publish_audio(self):
        path = self.root / "bad.json"
        for text in ("null", "{}", '{"keep_seconds":[[true,2]]}', '{"keep_seconds":[[0,3],[1,5]]}'):
            path.write_text(text)
            self.invoke("--edits", path, status=1)
        self.assertFalse((self.root / "two voices.edited.mp3").exists())
