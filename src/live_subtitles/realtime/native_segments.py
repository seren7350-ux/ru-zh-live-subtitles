"""Publish stable sentences without resetting GigaAM until an acoustic endpoint."""
from dataclasses import replace
import time

import numpy as np

from ..vendor.whisperlivekit_sentences import active_sentence
from .confirmed_speech import ConfirmedSpeech
from .semantic import SemanticRules, unfinished_condition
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
    def __init__(self, recognizer, *, on_preview=None, on_pause=None, can_pretranslate=None,
                 smart_segments=False, terms=(), on_prediction=None, on_prefix=None, **settings):
        self.smart_segments = smart_segments
        self.rules = SemanticRules(terms)
        self.on_prediction = on_prediction
        self.on_prefix = on_prefix
        self._prefix_words = 0
        self._carry: ConfirmedSpeech | None = None
        self._condition_end: int | None = None
        self._pauses: list[float] = []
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
        self._prefix_words = 0
        self._pauses.clear()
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

    @property
    def carried_text(self) -> str:
        return self._carry.russian_text if self._carry else ""

    def _with_carry(self, text):
        return f"{self.carried_text} {text}".strip() if self._carry else text

    def _drain_carry(self):
        if not self._carry:
            return ()
        cue, self._carry = self._carry, None
        self.preview = ""
        return (cue,)

    def _preview(self):
        if self.on_preview:
            text = active_sentence(self.carried_text.split() + [word.text for word in self.words])
            if text != self.preview:
                self.preview = text
                self.on_preview(text)

    def _take(self, words, cut, *, forced=False, next_preview="", joins_next=False):
        origin = self.endpoint.origin
        assert origin is not None
        text = " ".join(word.text for word in words).strip()
        cue = ConfirmedSpeech(self.cue_start, cut, origin+self.cue_start/16000,
                              origin+cut/16000, forced, text, self.decode_seconds, next_preview, joins_next)
        if text and self._carry:
            cue = replace(cue, start_sample=self._carry.start_sample, started_at=self._carry.started_at,
                          russian_text=self._with_carry(text), asr_seconds=cue.asr_seconds + self._carry.asr_seconds)
            self._carry = None
        self.cue_start = cut
        self._prefix_words = 0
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
        joins_next = False
        if self.smart_segments:
            vad = endpoint.endpoint
            if vad.temp_end:
                safe_end = min(safe_end, vad.temp_end - 512 + vad.speech_pad_samples - self.start - 16)
            observed = (vad.current_sample - self.cue_start) / 16000
            count, joins_next = self.rules.choose(
                self.words, elapsed, observed=observed, safe_end=safe_end,
                prefix=self.carried_text, pauses=self._pauses, minimum=endpoint.minimum / 16000,
                continued_condition=self._condition_end == self.cue_start,
            )
            if (not count and len(self.words) >= 4 and self._carry is None
                    and self._condition_end != self.cue_start):
                inspect = getattr(self.recognizer, "next_word_hint", None)
                hint = inspect() if inspect else None
                if hint is not None:
                    count = self.rules.with_lookahead(
                        self.words, hint, elapsed, observed=observed, safe_end=safe_end,
                        pauses=self._pauses, minimum=endpoint.minimum / 16000,
                    )
                    joins_next = bool(count)
        else:
            count = sentence_boundary(self.words, elapsed, safe_end=safe_end)
        if not count:
            if (self.smart_segments and self.on_prefix and not endpoint.endpoint.temp_end
                    and len(self.words) >= self._prefix_words + 3
                    and (self.can_pretranslate is None or not self.can_pretranslate())):
                # Published RNNT words only, at most one replaceable CPU job.
                # Keep decoding and endpoint ownership entirely independent.
                self._prefix_words = len(self.words)
                assert endpoint.origin is not None
                start = self._carry.started_at if self._carry else endpoint.origin + self.cue_start / 16000
                self.pause_text = self._with_carry(" ".join(w.text for w in self.words))
                self.on_prefix(self.pause_text, priority=3, started_at=start)
                self.pause_text = ""
            if (self.smart_segments and self.on_prediction and len(self.words) >= 5
                    and not endpoint.endpoint.temp_end
                    and observed >= 2.8 and any(w.text.endswith((",", ":", ";")) for w in self.words[:-1])
                    and (not self.can_pretranslate or self.can_pretranslate())):
                # A transition may already be visible while the stability
                # window is open. Forecast the prefix over published words
                # only. Neither the acoustic clock nor the live cue moves.
                likely = self.rules.boundary(
                    self.words, elapsed, observed=observed + 2.56, safe_end=safe_end,
                    prefix=self.carried_text, pauses=self._pauses,
                    minimum=endpoint.minimum / 16000,
                    continued_condition=self._condition_end == self.cue_start)
                if 0 < likely < len(self.words):
                    self._predict(self.words[:likely], paused=True)
            return ()
        cut = self.start + round(self.words[count-1].end * 16000)
        if cut - self.cue_start < endpoint.minimum:
            return ()
        # Send the remainder in the same event. A separate preview sent now
        # would be erased by the confirmation, flashing the old sentence.
        self.preview = active_sentence([word.text for word in self.words[count:]])
        result = self._take(self.words[:count], cut, next_preview=self.preview, joins_next=joins_next)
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
        # A forced acoustic boundary may land after a negation or inside a
        # term. Carry only words already owned by the old acoustic segment.
        # Never feed that audio to the recognizer a second time.
        carry = self.rules.carry_count(words) if self.smart_segments and segment.forced_split else 0
        if carry and carry < len(words):
            cut = segment.start_sample + round(words[-carry-1].end * 16000)
            if cut - self.cue_start < 16 or segment.end_sample - cut < 16:
                carry = 0
        if carry and not (self._carry and carry == len(words)):
            tail = " ".join(w.text for w in words[-carry:])
            result = None
            if carry < len(words):
                result = self._take(words[:-carry], cut, forced=True, next_preview=tail)
            self._carry = self._take(words[-carry:], segment.end_sample, forced=True)
        else:
            result = self._take(words, segment.end_sample, forced=segment.forced_split)
        # A forced split may separate the initial "если" from ", то".
        # Only a cue beginning at the exact cut can inherit that relation.
        self._condition_end = (segment.end_sample if self.smart_segments and segment.forced_split
                               and result and unfinished_condition(result.russian_text) else None)
        self.start = None
        if self.endpoint.speech_start is not None:
            self._open(self.endpoint.start, (pcm for _, pcm, _ in self.endpoint.records))
        else:
            self.words.clear()
        if result is not None and not result.russian_text and self.preview and self.on_preview:
            self.on_preview("")
        self.preview = ""
        self.paused = False
        if result is None:
            self._preview()
            return ()
        if not result.russian_text:
            if self.on_pause:
                self.on_pause("")
            self.empty_transcripts += 1
            return self._drain_carry()
        return (result,)

    def _predict(self, words, *, paused):
        if not self.on_prediction or not self.smart_segments:
            return
        if self.can_pretranslate is not None and not self.can_pretranslate():
            return
        priority = self.rules.prediction(words, paused=paused)
        if priority is None:
            return
        self.pause_text = self._with_carry(" ".join(w.text for w in words))
        origin = self.endpoint.origin
        assert origin is not None
        started_at = self._carry.started_at if self._carry else origin + self.cue_start / 16000
        self.on_prediction(self.pause_text, priority=priority, started_at=started_at)
        self.pause_text = ""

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
            self.on_prediction = None
            return
        if self.smart_segments and self.on_prediction:
            self._predict(self.words + extra, paused=True)
            return
        text = self._with_carry(" ".join(word.text for word in self.words + extra).strip())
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
        if self._carry and self.endpoint.speech_start is None and (
                self.endpoint.start is None or self.endpoint.endpoint.current_sample - self._carry.end_sample >= 16000):
            return self._drain_carry()
        if self.endpoint.start is None:
            if self.start is not None:
                self._discard_short()
        vad = self.endpoint.endpoint
        if self.smart_segments and self.start is not None and vad.temp_end:
            pause = (vad.temp_end - self.start) / 16000
            if vad.current_sample - vad.temp_end >= 1536 and (not self._pauses or self._pauses[-1] != pause):
                self._pauses.append(pause)
        packet = getattr(self.recognizer, "samples_until_packet", 10240) if self.smart_segments else 10240
        updated = self.samples >= packet and self._decode()
        if updated:
            if self.smart_segments or not self.endpoint.endpoint.temp_end:
                sentence = self._sentence()
                if sentence:
                    return sentence
            if not vad.temp_end:
                self._predict(self.words, paused=False)
            self._preview()
        if self.on_pause:
            self._pause()
        return ()

    def flush(self):
        ready = self.endpoint.flush()
        if ready:
            return self._commit(ready[0])
        self._discard_short()
        return self._drain_carry()
