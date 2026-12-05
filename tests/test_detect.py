import math
import unittest
from unittest.mock import Mock, patch

import numpy as np

from skip_speaker import detect
from skip_speaker.media import RATE

TARGET = np.array([1.0, 0.0])
OTHER = np.array([0.0, 1.0])


class CutTests(unittest.TestCase):
    def test_nested_overlaps_and_short_remnants(self):
        self.assertEqual(
            detect.remaining([(5, 6), (2, 4), (3, 3.5), (6.1, 9)], 10), [(0, 2), (4, 5), (9, 10)]
        )
        self.assertEqual(detect.remaining([(0, 10)], 10), [])

    def test_limit_counts_inserted_pauses(self):
        self.assertEqual(detect.trim([(1, 5), (10, 20)], 6, 0.25), [(1, 5), (10, 11.75)])
        self.assertEqual(detect.trim([(1, 5), (10, 20)], 4, 0.25), [(1, 5)])

    def test_invalid_reference(self):
        with self.assertRaises(ValueError):
            detect.Voices.reference(None, np.zeros(3 * RATE))

    def test_adaptation_uses_only_confident_examples(self):
        weak = np.array([0.6, 0.8])
        strong = np.array([0.8, 0.6])
        labels, local, others = detect.adapt({1: weak, 2: strong, 3: OTHER}, TARGET, 0.56)
        self.assertEqual(labels, {1, 2})
        np.testing.assert_allclose(local, detect.unit(TARGET + strong))
        np.testing.assert_allclose(others, [OTHER])

    def test_restore_other_speaker_but_protect_overlap(self):
        audio = np.ones(10 * RATE, dtype=np.float32)
        voices = Mock()
        voices.vector.return_value = OTHER
        # A mixed label spans an entire reply. Simultaneous speech must stay cut.
        spans = detect.Voices.refine(
            voices, audio, [(0, 10, 0), (4, 6, 1)], {0}, TARGET, [OTHER], 0.56
        )
        deleted = detect.mask(spans, 1000)
        self.assertFalse(deleted[200])
        self.assertTrue(deleted[400:600].all())
        self.assertFalse(deleted[800])

    def test_second_pass_finds_missed_reply_and_rejects_better_match(self):
        audio = np.ones(6 * RATE, dtype=np.float32)
        voices = Mock()
        voices.vector.return_value = np.array([0.6, 0.8])
        args = (voices, audio, [(0, 6, 1)], set(), TARGET)
        self.assertEqual(detect.Voices.refine(*args, [], 0.56), [(0, 6)])
        self.assertEqual(detect.Voices.refine(*args, [OTHER], 0.56), [])

    @patch("skip_speaker.detect.samples")
    @patch("skip_speaker.detect.Voices")
    def test_absent_external_voice_does_not_create_a_misleading_edit(self, factory, read):
        voices = factory.return_value
        voices.profiles.return_value = {}
        voices.refine.return_value = []
        with self.assertRaisesRegex(ValueError, "No matching speech"):
            detect.analyze("source", 5, "reference", 0, 5, 0.56, math.inf, 0.18)

    @patch("skip_speaker.detect.samples")
    @patch("skip_speaker.detect.Voices")
    def test_selected_source_range_is_removed_even_across_blocks_without_matching(
        self, factory, read
    ):
        voices = factory.return_value
        voices.profiles.return_value = {}
        voices.refine.return_value = []
        warnings = []
        with patch.object(detect, "BLOCK", 30):
            kept = detect.analyze(
                "source", 50, "source", 26, 10, 0.56, math.inf, 0.18, warnings=warnings
            )
        self.assertEqual(len(warnings), 1)
        self.assertIn("No automatic matches", warnings[0])
        self.assertEqual(kept, [(0, 26), (36, 50)])

    @patch("skip_speaker.detect.samples")
    @patch("skip_speaker.detect.Voices")
    def test_labels_can_change_at_chunk_boundary(self, factory, read):
        # Both windows see the same physical turn straddling the boundary.
        voices = factory.return_value
        voices.reference.return_value = TARGET
        voices.profiles.side_effect = [{1: OTHER, 2: TARGET}, {1: TARGET, 2: OTHER}]
        voices.refine.side_effect = [[(28, 34)], [(10, 16)]]
        with patch.object(detect, "BLOCK", 30):
            kept = detect.analyze("source", 50, "reference", 0, 20, 0.56, math.inf, 0.18)
        self.assertEqual(kept, [(0, 28), (34, 50)])
        self.assertEqual([call.args[2] for call in voices.refine.call_args_list], [{2}, {1}])


if __name__ == "__main__":
    unittest.main()
