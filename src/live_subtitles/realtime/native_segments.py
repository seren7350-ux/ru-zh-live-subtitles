"""Feed each active utterance to GigaAM incrementally and commit at acoustic endpoints."""
import time

import numpy as np

from ..vendor.whisperlivekit_sentences import active_sentence
from .confirmed_speech import ConfirmedSpeech
from .upstream_segments import UpstreamSegmenter


class NativeSegmenter:
    def __init__(self, recognizer, *, on_preview=None, **settings):
        self.on_preview = on_preview
        self.preview = ""
        self.recognizer = recognizer
        self.endpoint = UpstreamSegmenter(**settings)
        self.start = None
        self.pending = []
        self.samples = 0
        self.words = []
        self.decode_seconds = 0.
        self.empty_transcripts = 0

    @property
    def ignored_short_segments(self):
        return self.endpoint.ignored_short_segments

    def _open(self, start, pieces):
        self.start = start
        self.recognizer.reset()
        self.pending = list(pieces)
        self.samples = sum(map(len, self.pending))
        self.words.clear()
        self.decode_seconds = 0.

    def _decode(self, final=False):
        began = time.perf_counter()
        previous = len(self.words)
        if self.samples:
            self.words.extend(self.recognizer.accept(np.concatenate(self.pending)).words or ())
            self.pending.clear()
            self.samples = 0
        if final:
            self.words.extend(self.recognizer.finish().words or ())
        self.decode_seconds += time.perf_counter() - began
        if not final and self.on_preview and len(self.words) > previous:
            text = active_sentence([word.text for word in self.words])
            if text != self.preview:
                self.on_preview(text)
                self.preview = text

    def _commit(self, segment):
        self._decode(final=True)
        words = self.words
        if segment.forced_split:
            # A valley can precede the last packet. Decode its retained tail
            # in the next utterance, publishing only words on this side now.
            boundary = (segment.end_sample - segment.start_sample) / 16000
            words = [word for word in words if (word.start + word.end) / 2 < boundary]
        text = " ".join(word.text for word in words).strip()
        result = ConfirmedSpeech(segment.start_sample, segment.end_sample, segment.started_at,
                                 segment.ended_at, segment.forced_split, text, self.decode_seconds)
        self.start = None
        if self.endpoint.start is not None:
            self._open(self.endpoint.start, (pcm for _, pcm, _ in self.endpoint.records))
        if not text and self.preview and self.on_preview:
            self.on_preview("")
        self.preview = ""
        if not text:
            self.empty_transcripts += 1
            return ()
        return (result,)

    def process(self, samples, probability, started_at, *, valid_samples=None):
        ready = self.endpoint.process(samples, probability, started_at, valid_samples=valid_samples)
        if self.start is not None:
            audio = samples[:valid_samples]
            self.pending.append(audio)
            self.samples += len(audio)
        elif ready:
            self._open(ready[0].start_sample, (ready[0].samples,))
        elif self.endpoint.start is not None:
            self._open(self.endpoint.start, (pcm for _, pcm, _ in self.endpoint.records))
        if ready:
            return self._commit(ready[0])
        if self.endpoint.start is None:
            if self.preview and self.on_preview:
                self.on_preview("")
            self.preview = ""
            self.start = None
            self.pending.clear()
            self.samples = 0
        elif self.samples >= 10240:
            self._decode()
        return ()

    def flush(self):
        ready = self.endpoint.flush()
        return self._commit(ready[0]) if ready else ()
