import subprocess
import tempfile
import unittest
import wave
from pathlib import Path

import numpy as np

from skip_speaker.render import duration, render


class RenderTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.source = self.root / "source.wav"
        # Distinct channels and levels make swapped channels and bad offsets visible.
        with wave.open(str(self.source), "wb") as wav:
            wav.setparams((2, 2, 48000, 0, "NONE", ""))
            left = np.repeat([4096, 8192, 12288], 48000)
            wav.writeframes(np.column_stack([left, -left]).astype("<i2").tobytes())

    def test_exact_cuts_fades_and_gap(self):
        out = self.root / "nested" / "test.wav"
        render(self.source, out, [(0.25, 0.75), (2.25, 2.75)], gap=0.125, fade=0.01)
        self.assertEqual(duration(out), 1.125)
        raw = subprocess.check_output(["ffmpeg", "-v", "error", "-i", str(out), "-f", "s16le", "-"])
        frames = np.frombuffer(raw, "<i2").reshape(-1, 2)
        np.testing.assert_array_equal(frames[1000], [4096, -4096])
        np.testing.assert_array_equal(frames[-1000], [12288, -12288])
        self.assertFalse(frames[23999:30001].any())
        self.assertEqual(frames[0, 0], 0)
        self.assertAlmostEqual(int(frames[240, 0]), 2048, delta=1)
        self.assertEqual(frames[-1, 0], 0)

    def test_compressed_and_long_span(self):
        for suffix in (".m4a", ".mp3"):
            out = self.root / ("test" + suffix)
            render(self.source, out, [(0, 2), (2.5, 3)], gap=0)
            self.assertAlmostEqual(duration(out), 2.5, delta=0.06)

    def test_invalid_and_existing_output(self):
        out = self.root / "test.wav"
        for spans in ([], [(1, 1)], [(0, 2), (1, 3)], [(-1, 1)]):
            with self.assertRaises(ValueError):
                render(self.source, out, spans)
        with self.assertRaises(RuntimeError):
            render(self.source, out, [(0, 5)])
        self.assertFalse(out.exists())
        with self.assertRaises(FileExistsError):
            render(self.source, self.source, [(0, 1)])
        self.assertEqual(duration(self.source), 3)


if __name__ == "__main__":
    unittest.main()
