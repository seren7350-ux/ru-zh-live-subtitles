"""Bind the upstream pause splitter and stateful RNNT to the capture sample clock."""
from __future__ import annotations

from collections import deque
import time

import numpy as np

from reference_live_translate import VADProcessor
from live_subtitles.realtime.confirmed_speech import ConfirmedSpeech


class StreamingSegmenter:
    """Decode during speech and hand confirmed text to the independent MT worker."""
    def __init__(self, recognizer, *, threshold=.5, min_segment_ms=300, max_segment_seconds=15,
                 min_silence_ms=600, pre_roll_ms=250, **unused):
        self.recognizer = recognizer
        self.vad = VADProcessor(threshold=threshold, min_speech_duration=min_segment_ms / 1000,
                                max_speech_duration=max_segment_seconds)
        self.vad._silence_limit = self.vad._seconds_to_chunks(min_silence_ms / 1000)
        self.vad._pre_buffer = deque(maxlen=round(pre_roll_ms / 32))
        self.origin = None
        self.position = 0
        self.start = None
        self.pending = []
        self.pending_count = 0
        self.words = []
        self.asr_seconds = 0.
        self.ignored_short_segments = 0
        self.empty_transcripts = 0
        self.idle_samples = 0

    def _start(self, start, chunks):
        self.recognizer.reset()
        self.start = start
        self.pending = list(chunks)
        self.pending_count = sum(map(len, self.pending))
        self.words.clear()
        self.asr_seconds = 0.

    def _decode(self, final=False):
        tick = time.perf_counter()
        if self.pending_count:
            result = self.recognizer.accept(np.concatenate(self.pending))
            self.words.extend(result.words or ())
            self.pending.clear()
            self.pending_count = 0
        if final:
            self.words.extend(self.recognizer.finish().words or ())
        self.asr_seconds += time.perf_counter() - tick

    def _commit(self, cut, forced):
        self._decode(final=True)
        # A confidence valley can lie behind the latest RNNT packet. Publish
        # only words on the emitted side, then restart with the retained PCM.
        emitted = [w for w in self.words if not forced or self.start + round(w.start * 16000) < cut]
        text = " ".join(w.text for w in emitted)
        end = min(cut, self.start + round(emitted[-1].end * 16000) + 1600) if emitted else cut
        item = ConfirmedSpeech(self.start, end, self.origin+self.start/16000,
                               self.origin+end/16000, forced, text.strip(), self.asr_seconds)
        self.start = None
        self.words.clear()
        if self.vad._speech_buffer:
            self._start(cut, self.vad._speech_buffer)
        if not item.russian_text:
            self.empty_transcripts += 1
            return ()
        return (item,)

    def process(self, samples, probability, started_at, *, valid_samples=None):
        if self.origin is None:
            self.origin = started_at
        audio = samples[:valid_samples]
        self.position += len(audio)
        # Upstream can retain a very short utterance for merging. Preserve its
        # exact timeline only while the following silence still fits the pre-roll.
        if self.start is not None and not self.vad._is_speaking:
            if self.idle_samples + len(audio) > self.vad._pre_buffer.maxlen * 512:
                self.vad._reset()
                self.start = None
                self.pending.clear()
                self.pending_count = 0
                self.words.clear()
                self.ignored_short_segments += 1
            self.idle_samples += len(audio)
        else:
            self.idle_samples = 0
        # Keep all decisions and remainders from LiveTranslate. The packet
        # decoder receives audio only from the active utterance.
        emitted = self.vad.process_chunk(audio, probability)
        if self.start is None:
            if self.vad._is_speaking:
                self._start(self.position-self.vad._speech_samples, self.vad._speech_buffer)
        else:
            self.pending.append(audio)
            self.pending_count += len(audio)
        if emitted is not None and self.start is not None:
            cut = self.position-self.vad._speech_samples
            return self._commit(cut, self.vad.last_forced)
        if self.start is not None and not self.vad._speech_buffer:
            self.ignored_short_segments += 1
            self.start = None
            self.pending.clear()
            self.pending_count = 0
        if self.start is not None and self.pending_count >= 10240:
            self._decode()
        return ()

    def flush(self):
        if self.start is None or self.vad.flush() is None:
            return ()
        return self._commit(self.position, False)
