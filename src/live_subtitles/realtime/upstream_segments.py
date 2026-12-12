"""Single-pass Silero endpoints with LiveTranslate confidence-valley cuts at the duration cap."""
from collections import deque
from itertools import islice
from math import isfinite

import numpy as np

from ..vendor.live_translate_vad import find_best_split_index
from ..vendor.whisper_vad_iterator import VADIterator
from .segmenter import AudioSegment


class UpstreamSegmenter:
    # 64 Silero blocks cover 2.048 s. The upstream search considers the
    # last 70% of that history, bounding the audio replay after a forced cut.
    valley_window_blocks = 64

    def __init__(self, *, threshold=.5, negative_threshold=.35, min_silence_ms=600,
                 speech_pad_ms=100, pre_roll_ms=250, min_segment_ms=300,
                 max_segment_seconds=15.):
        if not 0 <= negative_threshold < threshold <= 1:
            raise ValueError("VAD thresholds must satisfy 0 <= negative < threshold <= 1.")
        if min_silence_ms <= 0 or min_segment_ms <= 0 or max_segment_seconds <= 0:
            raise ValueError("Silence and segment duration must be positive.")
        if speech_pad_ms < 0 or pre_roll_ms < 0:
            raise ValueError("Negative speech padding is invalid.")
        if not isfinite(max_segment_seconds*16000):
            raise ValueError("Maximum segment duration must be finite.")
        self.minimum = round(min_segment_ms*16)
        self.maximum = round(max_segment_seconds*16000)
        if self.maximum < self.minimum or self.minimum < 1:
            raise ValueError("Maximum segment duration must cover the minimum segment length.")
        self.endpoint = VADIterator(threshold, negative_threshold, round(min_silence_ms*16),
                                    round(speech_pad_ms*16))
        # Leave room for speech even when the requested lookback exceeds the cap.
        self.pre_roll = min(round(pre_roll_ms*16), self.maximum - self.minimum)
        self.records: deque[tuple[int, np.ndarray, float]] = deque()
        self.start: int | None = None
        self.utterance_start = 0
        self.speech_start: int | None = None
        self.origin: float | None = None
        self.ignored_short_segments = 0

    def _discard_before(self, cut):
        while self.records:
            offset, pcm, confidence = self.records[0]
            if offset + len(pcm) <= cut:
                self.records.popleft()
            else:
                if offset < cut:
                    self.records[0] = (cut, pcm[cut-offset:], confidence)
                break

    def _emit(self, cut, forced=False):
        start, speech_start = self.start, self.speech_start
        assert start is not None and self.origin is not None
        pieces = [pcm[:cut-offset] for offset, pcm, _ in self.records if offset < cut]
        self._discard_before(cut)
        # A forced cut can fall in the middle of a pause. Keep that audio
        # until VAD resolves the pause, but never emit a quiet tail on its own.
        self.start = cut if forced else None
        self.speech_start = None
        if forced:
            self.speech_start = next((offset for offset, _, p in self.records
                                      if self._continuation(p)), None)
        if self.endpoint.temp_end and self.endpoint.temp_end <= cut:
            self.endpoint.temp_end = 0
        if self.start is None:
            self.endpoint.triggered = False
            self.endpoint.temp_end = 0
        if speech_start is None or cut <= speech_start:
            return ()
        # Keep short syllables that straddle a cut. A fresh burst after a
        # gap still has to clear the noise floor, even after a forced cut.
        continuous = start != self.utterance_start and speech_start == start
        if not continuous and cut - start < self.minimum:
            self.ignored_short_segments += 1
            return ()
        return (AudioSegment(np.concatenate(pieces), start, cut, self.origin+start/16000,
                             self.origin+cut/16000, forced),)

    def _continuation(self, probability):
        return probability > 0 and probability >= self.endpoint.negative_threshold

    def process(self, samples, probability, started_at, *, valid_samples=None):
        if samples.shape != (512,) or samples.dtype != np.float32 or not 0 <= probability <= 1:
            raise ValueError("Expected a float32 512-sample block and a finite speech probability.")
        if valid_samples is not None and not 0 < valid_samples <= len(samples):
            raise ValueError("Invalid last block length.")
        offset = self.endpoint.current_sample
        if self.origin is None:
            self.origin = started_at - offset/16000
        audio = samples[:valid_samples]
        self.records.append((offset, audio, probability))
        boundary = self.endpoint(probability, len(audio))
        now = self.endpoint.current_sample
        if self.start is None:
            if boundary is None or "start" not in boundary:
                self._discard_before(now - self.pre_roll)
                return ()
            self._discard_before(offset - self.pre_roll)
            self.start = self.records[0][0]
            self.utterance_start = self.start
            self.speech_start = offset
        elif self.speech_start is None and self._continuation(probability):
            self.speech_start = offset
        if boundary and "end" in boundary:
            return self._emit(min(boundary["end"], now))
        if now - self.start >= self.maximum:
            if self.speech_start is None:
                return self._emit(now)
            start = max(0, len(self.records) - self.valley_window_blocks)
            history = [record[2] for record in islice(self.records, start, None)]
            index = find_best_split_index(history, self.endpoint.threshold)
            cut = self.records[start + index][0] if index > 0 else now
            if cut - self.start < self.minimum or cut <= self.speech_start:
                cut = now
            return self._emit(cut, forced=True)
        return ()

    def flush(self):
        return self._emit(self.endpoint.current_sample) if self.start is not None else ()
