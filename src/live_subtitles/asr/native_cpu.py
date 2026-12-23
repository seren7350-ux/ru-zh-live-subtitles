"""Single-stream CPU port of GigaAM's ONNX encoder and greedy RNNT decoder.

The cache layout and packet/blank handling follow GigaAM e9bbf2e's onnx_utils,
streaming and decoding modules. The NumPy STFT follows onnx-asr 0.12.0.
The mel filters and window come from the checkpoint's own feature extractor.
"""
from copy import copy
from dataclasses import dataclass, field, replace
import json
from pathlib import Path
import time

import numpy as np

from ..vendor.gigaam_timestamps import TranscriptionResult, Word, _publish, frames_to_words


@dataclass
class _DecoderState:
    tokens: list = field(default_factory=list)
    frames: list = field(default_factory=list)
    published: str = ""
    published_words: int = 0
    published_tokens: int = 0
    offset: int = 0
    prediction: np.ndarray | None = None
    hidden: tuple | None = None


class _Tokenizer:
    def __init__(self, path):
        from sentencepiece import SentencePieceProcessor
        self.model = SentencePieceProcessor(model_file=str(path))
        self.blank = len(self.model)

    def decode(self, tokens):
        return self.model.decode(tokens)

    def id_to_str(self, token):
        return self.model.id_to_piece(token)


class _Session:
    def __init__(self, path, threads):
        import onnxruntime as ort
        options = ort.SessionOptions()
        options.intra_op_num_threads = threads
        options.inter_op_num_threads = 1
        options.add_session_config_entry("session.intra_op.allow_spinning", "0")
        options.add_session_config_entry("session.inter_op.allow_spinning", "0")
        self.session = ort.InferenceSession(str(path), sess_options=options, providers=["CPUExecutionProvider"])
        self.inputs = [item.name for item in self.session.get_inputs()]

    def __call__(self, *values):
        return self.session.run(None, dict(zip(self.inputs, map(np.ascontiguousarray, values), strict=True)))


class NativeCpuRecognizer:
    sample_rate = 16000
    word_timestamps = True

    def __init__(self, directory: Path, *, features=None, threads=2):
        self.directory = directory
        self.features = features or directory / "features.npz"
        self.threads = threads
        self.model_load_count = 0
        self.model_load_seconds = 0.
        self.early_questions = False

    def prepare(self):
        if self.model_load_count:
            return self.model_load_seconds
        began = time.perf_counter()
        manifest = json.loads((self.directory / "streaming.json").read_text(encoding="utf-8"))
        self._frame_ms = manifest["frame_shift_ms"]
        self.packet = int(manifest["future_context_ms"] / self._frame_ms) * manifest["subsampling_factor"]
        self.front_spec = manifest["frontend"]["states"]
        self.cache_spec = manifest["states"]
        self.frontend = _Session(self.directory / manifest["frontend"]["file"], self.threads)
        self.encoder = _Session(self.directory / manifest["step"]["file"], self.threads)
        prefix = manifest["model_name"] + "_e2e_"
        self.decoder = _Session(self.directory / (prefix + "decoder.onnx"), 1)
        self.joint = _Session(self.directory / (prefix + "joint.onnx"), 1)
        self.tokenizer = _Tokenizer(self.directory / (prefix + "tokenizer.model"))
        with np.load(self.features, allow_pickle=False) as data:
            self.window, self.filters = data["window"], data["filters"]
        self.reset()
        self.model_load_count = 1
        self.model_load_seconds = time.perf_counter()-began
        return self.model_load_seconds

    def reset(self):
        self.wave = np.empty(0, dtype=np.float32)
        self.pending = np.empty((1, 64, 0), dtype=np.float32)
        self._samples = 0
        self.position = np.zeros(1, np.int64)
        self.valid = np.zeros(1, np.int64)
        self.front = [np.zeros(s["shape"], s["dtype"]) for s in self.front_spec]
        self.caches = [np.zeros(s["shape"], s["dtype"]) for s in self.cache_spec]
        self.state = _DecoderState()
        self.finished = False

    def _features(self, audio):
        self._samples += audio.size
        self.wave = np.concatenate((self.wave, audio))
        if len(self.wave) < 320:
            return
        frames = np.lib.stride_tricks.sliding_window_view(self.wave, 320)[::160]
        spectrum = np.abs(np.fft.rfft(frames*self.window, 320)).astype(np.float32) ** 2
        features = np.log(np.clip(spectrum @ self.filters, 1e-9, 1e9))
        self.pending = np.concatenate((self.pending, features.T[None]), axis=2)
        self.wave = self.wave[len(frames)*160:].copy()

    def _decode(self, encoded, count):
        state = self.state
        position = repeats = 0
        while position < count:
            if state.prediction is None:
                if state.hidden is None:
                    state.hidden = tuple(np.zeros((1, 1, 320), np.float32) for _ in range(2))
                label = state.tokens[-1] if state.tokens else self.tokenizer.blank
                value, h, c = self.decoder(np.array([[label]], np.int64), *state.hidden)
                state.prediction = value.transpose(0, 2, 1)
                state.hidden = (h, c)
            # The prediction is invariant across blank frames. GigaAM scores
            # up to eight frames together and consumes until the first label.
            window = min(8, count-position)
            scores, = self.joint(encoded[:, :, position:position+window], state.prediction)
            labels = scores[0, :, 0].argmax(axis=-1)
            emitted = np.flatnonzero(labels != self.tokenizer.blank)
            if not len(emitted):
                position += window
                repeats = 0
                continue
            delta = int(emitted[0])
            position += delta
            repeats = 1 if delta else repeats+1
            state.tokens.append(int(labels[delta]))
            state.frames.append(state.offset+position)
            state.prediction = None
            if repeats >= 10:
                position += 1
                repeats = 0
        state.offset += count

    def _advance(self, final):
        total = self.pending.shape[2]
        count = total if final else total//self.packet*self.packet
        if count:
            physical = ((count+self.packet-1)//self.packet)*self.packet
            features = self.pending[:, :, :count]
            if physical > count:
                features = np.pad(features, ((0,0),(0,0),(0,physical-count)))
            self.pending = self.pending[:, :, count:].copy()
            signal, length, *self.front = self.frontend(features, np.array([count], np.int64), *self.front)
            encoded, valid, self.position, self.valid, *self.caches = self.encoder(
                signal, length, self.position, self.valid, *self.caches)
            self._decode(encoded, int(valid[0]))
        self.finished = final
        # The greedy decoder only appends tokens. A literal question mark
        # followed by at least 120 ms of blank frames ends a word even if
        # nobody has started answering. Flush the word publisher only, never
        # the encoder, the remaining audio, or a speculative tail decode.
        state = self.state
        question = (self.early_questions and bool(state.tokens)
                    and (state.offset - state.frames[-1] - 1) * self._frame_ms >= 120
                    and self.tokenizer.id_to_str(state.tokens[-1]) == "?")
        if state.published_tokens:
            return self._publish_after_question(final or question)
        result = _publish(self, self.tokenizer, state, final or question)
        if question and not final:
            state.published_tokens = len(state.tokens)
        return result

    def _publish_after_question(self, flush: bool) -> TranscriptionResult:
        # An early '?' seals the published prefix. A later closing quote or
        # suffix can otherwise be grouped into an already emitted word. Keep
        # the full token history for RNNT and decode only new word timestamps.
        state = self.state
        start, stop = state.published_tokens, len(state.tokens)
        if not flush:
            while stop > start:
                piece = self.tokenizer.id_to_str(state.tokens[stop-1])
                if piece == " ":
                    break
                stop -= 1
                if piece.startswith("▁"):
                    break
        if stop == start:
            return TranscriptionResult("", [])
        words = frames_to_words(self.tokenizer, state.tokens[start:stop], state.frames[start:stop],
                                self._frame_ms / 1000)
        if flush:
            for word in words:
                word.end = min(word.end, self._samples / self.sample_rate)
        # Decode with the original prefix so SentencePiece retains spaces.
        text = self.tokenizer.decode(state.tokens[:stop])
        delta = text[len(state.published):]
        state.published = text
        state.published_tokens = stop
        state.published_words += len(words)
        return TranscriptionResult(delta, words)

    def next_word_hint(self) -> Word | None:
        """Inspect the unfinished word after a published boundary without consuming it."""
        state = self.state
        if (self.finished or len(state.tokens) <= state.published_tokens
                or (state.offset - state.frames[-1] - 1) * self._frame_ms < 80):
            return None
        for start in range(len(state.tokens) - 1, state.published_tokens - 1, -1):
            piece = self.tokenizer.id_to_str(state.tokens[start])
            if piece == " ":
                break
            if piece.startswith("▁"):
                words = frames_to_words(self.tokenizer, state.tokens[start:], state.frames[start:],
                                        self._frame_ms / 1000)
                return words[0] if words else None
        return None

    @property
    def samples_until_packet(self) -> int:
        # A 20 ms window with a 10 ms stride needs an extra half window
        # for the first packet. Do not wait another full 640 ms for it.
        frames = self.packet - self.pending.shape[2]
        return max(1, (frames + 1) * 160 - len(self.wave))

    def accept(self, audio):
        if self.finished:
            return TranscriptionResult("", [])
        self._features(audio)
        return self._advance(False)

    def finish(self):
        if self.finished:
            return TranscriptionResult("", [])
        return self._advance(True)

    def preview_end(self, audio):
        # ORT returns new cache tensors. Only the decoder's two lists mutate in place.
        draft = copy(self)
        draft.state = replace(self.state, tokens=self.state.tokens.copy(), frames=self.state.frames.copy())
        if audio.size:
            draft._features(audio)
        return draft.finish()
