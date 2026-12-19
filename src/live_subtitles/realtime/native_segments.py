"""Publish stable sentences without resetting GigaAM until an acoustic endpoint."""
import time

import numpy as np

from ..vendor.whisperlivekit_sentences import active_sentence
from .confirmed_speech import ConfirmedSpeech
from .upstream_segments import UpstreamSegmenter


def sentence_boundary(words, elapsed, *, safe_end=None):
    """Look for a stable continuation before releasing the prefix."""
    for i in range(len(words) - 1, 0, -1):
        if i < 3:
            break
        last = words[i-1]
        if safe_end is not None and round(last.end * 16000) > safe_end:
            continue
        duration = last.end - elapsed
        if duration < 1.6:
            break
        text = last.text.rstrip('»”")')
        following = words[i].text.lstrip('«“"(')
        if text.endswith(("!", "?")):
            return i
        # After a cut, keep a very short response with what follows. Otherwise
        # consecutive interjections consume the reading budget of the next cue.
        short_reply = elapsed > 0 and i == 3 and duration < 3
        if (not short_reply and text.endswith(".") and len(text) > 2 and text.count(".") == 1
                and following[:1].isupper() and following != "То"):
            return i
        # Keep lists, relative clauses and conditional pairs together.
        if duration < 5 or i < 6 or not text.endswith((":", ",")):
            continue
        if any(w.text.lower() == "если" for w in words[:i]):
            continue
        if text.endswith(":") and text[:-1].isalpha():
            return i
        if i+1 < len(words) and (following in ("но", "поэтому") or
                                following == "потому" and words[i+1].text == "что"):
            return i
    return 0


class NativeSegmenter:
    def __init__(self, recognizer, *, on_preview=None, on_pause=None, can_pretranslate=None, **settings):
        self.on_preview = on_preview
        self.on_pause = on_pause
        self.can_pretranslate = can_pretranslate
        self.paused = False
        self.preview = ""
        self.pause_text = ""
        self.recognizer = recognizer
        self.endpoint = UpstreamSegmenter(**settings)
        self.start = None
        self.cue_start = 0
        self.pending = []
        self.samples = 0
        self.words = []
        self.decode_seconds = 0.
        self.empty_transcripts = 0

    @property
    def ignored_short_segments(self):
        return self.endpoint.ignored_short_segments

    def _open(self, start, pieces):
        self.start = self.cue_start = start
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
        return len(self.words) > previous

    def _preview(self):
        if self.on_preview:
            text = active_sentence([word.text for word in self.words])
            if text != self.preview:
                self.preview = text
                self.on_preview(text)

    def _take(self, words, cut, *, forced=False, next_preview=""):
        origin = self.endpoint.origin
        assert origin is not None
        text = " ".join(word.text for word in words).strip()
        cue = ConfirmedSpeech(self.cue_start, cut, origin+self.cue_start/16000,
                              origin+cut/16000, forced, text, self.decode_seconds, next_preview)
        self.cue_start = cut
        self.decode_seconds = 0.
        return cue

    def _sentence(self):
        # A forced valley cut can rewind recent audio. Never publish words
        # from that region before we know which acoustic segment owns them.
        endpoint = self.endpoint
        assert self.start is not None
        elapsed = (self.cue_start - self.start) / 16000
        # The next word can share the very last RNNT frame. Reserve at least
        # one SRT millisecond for it in case the stream stops immediately.
        safe_end = min(endpoint.maximum - endpoint.valley_window_blocks * 512,
                       endpoint.endpoint.current_sample - self.start - 16)
        count = sentence_boundary(self.words, elapsed, safe_end=safe_end)
        if not count:
            return ()
        cut = self.start + round(self.words[count-1].end * 16000)
        if cut - self.cue_start < endpoint.minimum:
            return ()
        # Send the remainder in the same event. A separate preview sent now
        # would be erased by the confirmation, flashing the old sentence.
        self.preview = active_sentence([word.text for word in self.words[count:]])
        result = self._take(self.words[:count], cut, next_preview=self.preview)
        del self.words[:count]
        return (result,)

    def _commit(self, segment):
        self._decode(final=True)
        words = self.words
        if segment.forced_split:
            # A valley can precede the last packet. Decode its retained tail
            # in the next utterance, publishing only words on this side now.
            boundary = (segment.end_sample - segment.start_sample) / 16000
            words = [word for word in words if (word.start + word.end) / 2 < boundary]
        result = self._take(words, segment.end_sample, forced=segment.forced_split)
        self.start = None
        if self.endpoint.speech_start is not None:
            self._open(self.endpoint.start, (pcm for _, pcm, _ in self.endpoint.records))
        if not result.russian_text and self.preview and self.on_preview:
            self.on_preview("")
        self.preview = ""
        self.paused = False
        if not result.russian_text:
            if self.on_pause:
                self.on_pause("")
            self.empty_transcripts += 1
            return ()
        return (result,)

    def _pause(self):
        vad = self.endpoint.endpoint
        if not vad.temp_end or self.start is None:
            if self.paused:
                self.on_pause("")
                self.paused = False
            return
        # Ignore one-block dips. Decode at most one shadow tail per VAD pause.
        if self.paused or vad.current_sample - vad.temp_end < 512 or vad.current_sample - self.cue_start < 16000:
            return
        if self.can_pretranslate is not None and not self.can_pretranslate():
            # A replacement server may recover GPU offload on a subsequent cue.
            return
        self.paused = True
        tail = np.concatenate(self.pending) if self.pending else np.empty(0, np.float32)
        try:
            extra = self.recognizer.preview_end(tail).words or []
        except Exception:
            # An optional tail decode must never terminate live recognition.
            from ..diagnostic_logging import diagnostic_logger
            diagnostic_logger().warning("Disabling pretranslation after a failed tail decode.")
            self.paused = False
            self.on_pause = None
            return
        text = " ".join(word.text for word in self.words + extra).strip()
        if text.endswith((".", "!", "?", "…")):
            # Include the unpublished tail in redaction if the callback raises.
            self.pause_text = text
            self.on_pause(text)
            self.pause_text = ""

    def _discard_short(self):
        if self.preview and self.on_preview:
            self.on_preview("")
        self.preview = ""
        self.start = None
        self.pending.clear()
        self.samples = 0
        self.words.clear()
        if self.paused and self.on_pause:
            self.on_pause("")
        self.paused = False

    def process(self, samples, probability, started_at, *, valid_samples=None):
        ready = self.endpoint.process(samples, probability, started_at, valid_samples=valid_samples)
        if self.start is not None:
            audio = samples[:valid_samples]
            self.pending.append(audio)
            self.samples += len(audio)
        elif ready:
            self._open(ready[0].start_sample, (ready[0].samples,))
        elif self.endpoint.speech_start is not None:
            self._open(self.endpoint.start, (pcm for _, pcm, _ in self.endpoint.records))
        if ready:
            return self._commit(ready[0])
        if self.endpoint.start is None:
            if self.start is not None:
                self._discard_short()
        updated = self.samples >= 10240 and self._decode()
        if self.on_pause:
            self._pause()
        if updated:
            if not self.endpoint.endpoint.temp_end:
                sentence = self._sentence()
                if sentence:
                    return sentence
            self._preview()
        return ()

    def flush(self):
        ready = self.endpoint.flush()
        if ready:
            return self._commit(ready[0])
        self._discard_short()
        return ()
