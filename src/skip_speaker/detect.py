"""Identify the reference voice in bounded windows, then remove its turns."""

import math
import sys

import numpy as np
import sherpa_onnx as speech

from .media import RATE, samples, weights

BLOCK = 720
CONTEXT = 12
FRAMES_PER_SECOND = 100
SAMPLES_PER_FRAME = RATE // FRAMES_PER_SECOND


def unit(x):
    v = np.asarray(x, dtype=float)
    norm = np.linalg.norm(v)
    if not np.isfinite(norm) or norm < 1e-9:
        raise ValueError("Could not measure this voice. Try a clearer reference.")
    return v / norm


class Voices:
    def __init__(self):
        paths = weights()
        voice = speech.SpeakerEmbeddingExtractorConfig(model=paths["voices"], num_threads=1)
        segmentation = speech.OfflineSpeakerSegmentationModelConfig(
            pyannote=speech.OfflineSpeakerSegmentationPyannoteModelConfig(
                model=paths["segments"], window_shift_ratio=0.35
            ),
            num_threads=2,
        )
        config = speech.OfflineSpeakerDiarizationConfig(
            segmentation=segmentation,
            embedding=voice,
            clustering=speech.FastClusteringConfig(num_clusters=-1, threshold=0.52),
            min_duration_on=0.10,
            min_duration_off=0.25,
        )
        if not config.validate():
            raise RuntimeError("Could not load the speaker analysis files")
        self.detector = speech.OfflineSpeakerDiarization(config)
        self.encoder = speech.SpeakerEmbeddingExtractor(voice)

    def vector(self, audio):
        stream = self.encoder.create_stream()
        stream.accept_waveform(RATE, audio)
        stream.input_finished()
        if not self.encoder.is_ready(stream):
            raise ValueError("Insufficient speech. Use a longer, clear reference.")
        return unit(self.encoder.compute(stream))

    def reference(self, audio):
        if len(audio) < 2 * RATE or np.max(np.abs(audio)) < 0.001:
            raise ValueError("Choose at least two seconds of audible solo speech")
        chunks = np.array_split(audio, max(1, round(len(audio) / RATE / 8)))
        return unit(np.mean([self.vector(x) for x in chunks if np.max(np.abs(x)) >= 0.001], axis=0))

    def profiles(self, audio, turns):
        # Labels are local to each window. Compare the longest examples of each
        # voice with the same reference every time, even if a host is absent.
        result = {}
        for label in {s for _, _, s in turns}:
            intervals = sorted(((b - a, a, b) for a, b, s in turns if s == label), reverse=True)
            clips = []
            for length, a, b in intervals[:5]:
                if length < 0.3 or (clips and length < 1.5):
                    break
                mid = (a + b) / 2
                clip = audio[round(max(a, mid - 4) * RATE) : round(min(b, mid + 4) * RATE)]
                if len(clip) >= RATE * 0.3 and np.max(np.abs(clip)) > 0.001:
                    clips.append(self.vector(clip))
            if clips:
                result[label] = unit(np.mean(clips, axis=0))
        return result

    def turns(self, audio):
        if len(audio) < RATE or np.max(np.abs(audio)) < 0.001:
            return []

        def progress(n, total):
            if n % 100 == 0:
                print(f"  {n}/{total} analysis steps", file=sys.stderr, flush=True)
            return 0

        found = self.detector.process(audio, callback=progress).sort_by_start_time()
        return [
            (max(0, r.start), min(len(audio) / RATE, r.end), r.speaker)
            for r in found
            if r.start < len(audio) / RATE and r.end > 0
        ]

    def refine(self, audio, turns, targets, reference, rivals, threshold):
        """Recheck short replies in both directions, including inside a proposed cut."""
        initial = cuts(audio, turns, targets)
        # Use a 10 ms grid to combine many overlapping decisions.
        size = math.ceil(len(audio) / SAMPLES_PER_FRAME)
        removed = mask(initial, size)
        target = mask(((a, b) for a, b, s in turns if s in targets), size)
        other = mask(((a, b) for a, b, s in turns if s not in targets), size)
        rescue = []
        extra = []
        # Score two seconds of sound every 750 ms. Skip very short tails.
        for start in range(0, size - 74, 75):
            stop = min(start + 200, size)
            clip = audio[start * SAMPLES_PER_FRAME : stop * SAMPLES_PER_FRAME]
            if np.max(np.abs(clip)) < 0.001:
                continue
            vector = self.vector(clip)
            match = float(vector @ reference)
            rival = max((float(vector @ v) for v in rivals), default=-1.0)
            center = (start + stop) // 2
            # Short clips score lower than pooled examples. Only add a cut if
            # the selected voice also beats the nearest alternative.
            if not removed[center] and match >= threshold - 0.08 and match > rival + 0.06:
                extra.append((start / FRAMES_PER_SECOND, stop / FRAMES_PER_SECOND))
            elif rival >= 0.50 and match < threshold - 0.14 and rival > match + 0.15:
                # Trust the center of the clip, where adjacent speakers have less influence.
                rescue.append((center / FRAMES_PER_SECOND - 0.5, center / FRAMES_PER_SECOND + 0.5))

        # Require two consecutive windows before undoing a cut. Keep shared
        # speech cut because the two voices cannot be separated by editing time.
        safe = mask(((a, b) for a, b in merge(rescue) if b - a > 1), size)
        removed[safe & ~(target & other)] = False
        removed |= mask(extra, size)
        edges = np.flatnonzero(np.diff(np.r_[False, removed, False])).reshape(-1, 2)
        # Snap only after resolving competing labels, so every new boundary
        # gets the same quiet-point search as the original cuts.
        return [(quiet(audio, a, -1), quiet(audio, b, 1)) for a, b in edges / FRAMES_PER_SECOND]


def mask(spans, size):
    result = np.zeros(size, dtype=bool)
    for a, b in spans:
        result[max(0, round(a * FRAMES_PER_SECOND)) : max(0, round(b * FRAMES_PER_SECOND))] = True
    return result


def adapt(profiles, reference, threshold):
    """Use confident local examples while keeping the user's original voice as the anchor."""
    scores = {s: float(v @ reference) for s, v in profiles.items()}
    targets = {s for s, score in scores.items() if score >= threshold}
    strong = [v for s, v in profiles.items() if scores[s] >= max(0.7, threshold)]
    if strong:
        reference = unit(reference + unit(np.mean(strong, axis=0)))
    rivals = [v for s, v in profiles.items() if scores[s] < min(0.4, threshold - 0.1)]
    return targets, reference, rivals


def merge(spans, bridge=0.0):
    out = []
    for a, b in sorted(spans):
        if b <= a:
            continue
        if out and a <= out[-1][1] + bridge:
            out[-1] = (out[-1][0], max(out[-1][1], b))
        else:
            out.append((a, b))
    return out


def quiet(audio, t, direction):
    # Move slightly outward to the nearest low-energy point. Limit the
    # search so an adjacent reply loses as little of its first syllable as possible.
    edges = np.clip(t + direction * np.arange(0.015, 0.111, 0.005), 0, len(audio) / RATE)
    costs = []
    for i, edge in enumerate(edges):
        mid = round(edge * RATE)
        part = audio[max(0, mid - 120) : mid + 120]
        costs.append(10 * np.log10(1e-9 + np.mean(part**2)) + i * 0.45)
    return float(edges[np.argmin(costs)])


def cuts(audio, turns, targets):
    other = merge((a, b) for a, b, s in turns if s not in targets)
    raw = merge((a, b) for a, b, s in turns if s in targets)
    end = len(audio) / RATE
    out = []
    for a, b in raw:
        # Close excess dead air next to deleted speech. Keep room at both
        # ends of the surviving phrase. Target speech takes priority in overlaps.
        left = max((min(y, a) for x, y in other if x < a), default=0)
        right = min((max(x, b) for x, y in other if y > b), default=end)
        start = min(a, max(a - 1.5, left + 0.10))
        stop = max(b, min(b + 1.5, right - 0.10))
        if left == 0 and a < 1.6:
            start = 0
        if right == end and end - b < 1.6:
            stop = end
        out.append((start, stop))
    return merge(out, bridge=0.27)


def remaining(deleted, end):
    cursor = 0
    out = []
    for a, b in merge(deleted, bridge=0.27):
        if a - cursor >= 0.27:
            out.append((cursor, a))
        cursor = max(cursor, b)
    if end - cursor >= 0.27:
        out.append((cursor, end))
    return out


def trim(spans, limit, gap):
    result = []
    used = 0.0
    for a, b in spans:
        room = limit - used - (gap if result else 0)
        if room <= 0.001:
            break
        stop = min(b, a + room)
        used += stop - a + (gap if result else 0)
        result.append((a, stop))
        if stop < b:
            break
    return result


def analyze(
    source, length, reference_file, start, seconds, threshold, limit, gap, *, warnings=None
):
    voices = Voices()
    reference = voices.reference(samples(reference_file, start, seconds))
    selected = source == reference_file
    deleted = []
    matched = False
    previous_rivals = []
    for base in range(0, math.ceil(length), BLOCK):
        stop = min(length, base + BLOCK)
        offset = max(0, base - CONTEXT)
        print(
            f"Checking source {base / 60:.1f} to {stop / 60:.1f} min...",
            file=sys.stderr,
            flush=True,
        )
        audio = samples(source, offset, min(length, stop + CONTEXT) - offset)
        turns = voices.turns(audio)
        targets, local, rivals = adapt(voices.profiles(audio, turns), reference, threshold)
        print(
            f"  {len(targets)} matching voice groups. Checking short replies...",
            file=sys.stderr,
            flush=True,
        )
        # Reuse other speakers from the preceding window to recognize brief
        # appearances. Re-anchor the target independently to avoid drift.
        refined = voices.refine(audio, turns, targets, local, rivals + previous_rivals, threshold)
        previous_rivals = rivals
        for a, b in merge(refined, bridge=0.55):
            a, b = max(base, offset + a), min(stop, offset + b)
            if b > a:
                deleted.append((a, b))
                matched = True
        if selected and start < stop and start + seconds > base:
            deleted.append((max(base, start), min(stop, start + seconds)))
        kept = remaining(deleted, stop)
        if sum(b - a for a, b in kept) + gap * max(0, len(kept) - 1) >= limit:
            break
    if not matched:
        if not merge(deleted):
            raise ValueError(
                "No matching speech found in the requested audio. Try a clearer reference or lower --threshold."
            )
        message = "Only the selected reference interval was removed. No automatic matches found."
        print(message, file=sys.stderr, flush=True)
        if warnings is not None:
            warnings.append(message)
    return trim(kept, limit, gap)
