import json
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from live_subtitles.asr import native_cpu
from live_subtitles.vendor.gigaam_timestamps import Word, _publish, tokens_to_transcription


class _Pieces:
    pieces = ("▁При", "вет", "▁мир", "!", " ", "▁", "�")
    blank = len(pieces)

    def id_to_str(self, token):
        return self.pieces[token]

    def decode(self, tokens):
        return "".join(self.pieces[i] for i in tokens).replace("▁", " ").lstrip()


def test_token_boundaries_and_publication_only_emit_new_words():
    tokens = _Pieces()
    recognizer = SimpleNamespace(word_timestamps=True, _frame_ms=80, _samples=5600, sample_rate=16000)
    state = native_cpu._DecoderState(tokens=[0, 1], frames=[0, 1])
    assert _publish(recognizer, tokens, state, False).words == []
    state.tokens.extend([4, 5, 2, 3])
    state.frames.extend([2, 2, 3, 4])
    first = _publish(recognizer, tokens, state, False)
    assert str(first).strip() == "Привет"
    assert first.words == [Word("Привет", 0, 0.16)]
    assert _publish(recognizer, tokens, state, False).words == []
    final = _publish(recognizer, tokens, state, True)
    assert final.text.strip() == "мир!"
    assert final.words == [Word("мир!", 0.24, 0.35)]
    assert _publish(recognizer, tokens, state, True).text == ""
    assert tokens_to_transcription(tokens, [0, 1], [0, 1]).words is None


def test_right_context_never_advances_the_word_publisher():
    rec = native_cpu.NativeCpuRecognizer(Path("."))
    rec.tokenizer = _Pieces()
    rec._frame_ms = 80
    rec.finished = False
    rec._samples = 16000
    rec.state = native_cpu._DecoderState(tokens=[0, 1, 2], frames=[0, 1, 2], offset=3)
    assert _publish(rec, rec.tokenizer, rec.state, False).text == "Привет"
    assert rec.next_word_hint() is None
    rec.state.offset += 1
    assert rec.next_word_hint() == Word("мир", .16, .24)
    assert rec.state.published_words == 1 and not rec.state.published_tokens
    rec.state.tokens.append(3)
    rec.state.frames.append(4)
    rec.state.offset = 6
    assert rec.next_word_hint() == Word("мир!", .16, .4)
    assert _publish(rec, rec.tokenizer, rec.state, True).words == [Word("мир!", .16, .4)]
    rec.finished = True
    assert rec.next_word_hint() is None


@pytest.mark.parametrize("tokens, published", [([], 0), ([0, 1, 4], 0), ([0, 1, 5], 0), ([0, 1, 3], 3)])
def test_no_hint_after_a_space_or_flushed_question(tokens, published):
    rec = native_cpu.NativeCpuRecognizer(Path("."))
    rec.tokenizer = _Pieces()
    rec._frame_ms = 80
    rec.finished = False
    rec.state = native_cpu._DecoderState(tokens=tokens, frames=list(range(len(tokens))), offset=10,
                                         published_tokens=published)
    assert rec.next_word_hint() is None


def test_incomplete_text_only_chunk_does_not_publish_replacement_character():
    state = native_cpu._DecoderState(tokens=[0, 6], frames=[0, 1])
    recognizer = SimpleNamespace(word_timestamps=False)
    assert _publish(recognizer, _Pieces(), state, False).text == "При"
    state.tokens[-1] = 1
    assert _publish(recognizer, _Pieces(), state, True).text == "вет"


def test_ort_session_selects_cpu_and_packs_strided_inputs(tmp_path, monkeypatch):
    import onnxruntime

    def create(path, sess_options, providers):
        assert path == str(tmp_path / "test.onnx")
        assert providers == ["CPUExecutionProvider"]
        assert sess_options.intra_op_num_threads == 2 and sess_options.inter_op_num_threads == 1
        return SimpleNamespace(get_inputs=lambda: [SimpleNamespace(name="audio")], run=lambda _, feed: feed)

    monkeypatch.setattr(onnxruntime, "InferenceSession", create)
    session = native_cpu._Session(tmp_path / "test.onnx", 2)
    data = np.arange(10)[::2]
    packed = session(data)["audio"]
    assert packed.flags.c_contiguous and np.array_equal(packed, data)
    with pytest.raises(ValueError):
        session(data, data)


def _scores(labels):
    return (np.eye(_Pieces.blank + 1, dtype=np.float32)[labels][None, :, None, :],)


def test_native_recognizer_buffers_tail_and_keeps_preview_state_separate(tmp_path, monkeypatch):
    state = {"shape": [1], "dtype": "float32"}
    (tmp_path / "streaming.json").write_text(json.dumps({
        "model_name": "mock", "frame_shift_ms": 10, "future_context_ms": 20,
        "subsampling_factor": 1, "frontend": {"file": "front", "states": [state]},
        "step": {"file": "encode"}, "states": [state],
    }), encoding="utf8")
    np.savez(tmp_path / "features.npz", window=np.ones(320, dtype="f"),
             filters=np.ones((161, 64), dtype="f"))
    loads, calls = [], []

    def frontend(features, count, cache):
        calls.append((features.shape, int(count[0]), int(cache[0])))
        assert np.isfinite(features).all()
        assert not np.any(features[:, :, count[0]:])
        return features, count, cache + 1

    def encoder(signal, count, position, valid, cache):
        return signal, count, position + count, valid + count, cache + 1

    def decoder(label, h, c):
        assert label.shape == (1, 1) and h.shape == c.shape == (1, 1, 320)
        return label[:, :, None], h + 1, c + 1

    def joint(signal, prediction):
        last = int(prediction.item())
        labels = [_Pieces.blank] * signal.shape[2]
        if last == _Pieces.blank:
            labels[0] = 0
        elif last == 0:
            labels[0] = 1
        elif last == 1:
            labels[-1] = 2
        elif last == 2 and calls[-1][1] == 1:
            labels[0] = 3
        return _scores(labels)

    def load(path, threads):
        loads.append((path.name, threads))
        return {"front": frontend, "encode": encoder, "mock_e2e_decoder.onnx": decoder,
                "mock_e2e_joint.onnx": joint}[path.name]

    monkeypatch.setattr(native_cpu, "_Session", load)
    monkeypatch.setattr(native_cpu, "_Tokenizer", lambda _: _Pieces())
    rec = native_cpu.NativeCpuRecognizer(tmp_path, threads=3)
    assert rec.prepare() == rec.prepare()
    assert rec.model_load_count == 1 and [n for _, n in loads] == [3, 3, 1, 1]
    samples = np.zeros(160, dtype=np.float32)
    assert not rec.accept(samples).words and not rec.accept(samples).words
    assert not calls
    assert rec.accept(samples).words == [Word("Привет", 0., 0.01)]
    assert rec.preview_end(samples).words == [Word("мир!", 0.01, 0.03)]
    assert not rec.finished and rec.state.tokens == [0, 1, 2] and rec.state.frames == [0, 0, 1]
    assert rec.position.item() == 2 and rec.caches[0].item() == 1 and rec._samples == 480
    assert not rec.accept(samples).words
    assert rec.finish().words == [Word("мир!", 0.01, 0.03)]
    assert calls == [((1, 64, 2), 2, 0), ((1, 64, 2), 1, 1), ((1, 64, 2), 1, 1)]
    assert not rec.finish().words and not rec.accept(samples).words
    rec.reset()
    assert not rec.finished and not rec.state.tokens and not rec.position.any()
    assert not rec.finish().words


def test_decoder_caps_repeated_nonblank_tokens_per_frame(tmp_path):
    rec = native_cpu.NativeCpuRecognizer(tmp_path)
    rec.tokenizer = _Pieces()
    rec.state = native_cpu._DecoderState(offset=11)
    rec.decoder = lambda label, h, c: (label[:, :, None], h, c)
    rec.joint = lambda signal, _: _scores([0] * signal.shape[2])
    rec._decode(np.zeros((1, 1, 2)), 2)
    assert rec.state.frames == [11] * 10 + [12] * 10
    assert rec.state.offset == 13


@pytest.mark.parametrize("enabled", [True, False])
def test_only_stable_question_marks_publish_a_word_before_the_answer(tmp_path, enabled):
    recognizer = native_cpu.NativeCpuRecognizer(tmp_path)
    recognizer.tokenizer = _Pieces()
    recognizer.tokenizer.pieces += ("?",)
    recognizer.packet, recognizer._frame_ms = 64, 40
    recognizer._samples = 16000
    recognizer.pending = np.empty((1, 64, 0), dtype=np.float32)
    recognizer.early_questions = enabled
    state = recognizer.state = native_cpu._DecoderState(tokens=[0, 1, 7], frames=[1, 2, 3], offset=4)
    assert not recognizer._advance(False).words
    state.offset = 8
    question = recognizer._advance(False)
    assert [word.text for word in question.words] == (["Привет?"] if enabled else [])
    assert not recognizer.finished and not recognizer._advance(False).words
    state.tokens.extend([2, 3])
    state.frames.extend([9, 10])
    state.offset = 15
    next_packet = recognizer._advance(False)
    assert [word.text for word in next_packet.words] == ([] if enabled else ["Привет?"])
    assert [w.text for w in recognizer.finish().words] == ["мир!"]
    assert recognizer.finished and state.published_words == 2


def test_samples_until_packet_accounts_for_remaining_window_overlap(tmp_path):
    rec = native_cpu.NativeCpuRecognizer(tmp_path)
    rec.wave = np.empty(0)
    rec.pending = np.empty((1, 64, 0))
    rec.packet = 64
    assert rec.samples_until_packet == 10400
    rec.wave = np.empty(160)
    assert rec.samples_until_packet == 10240
    rec.pending = np.empty((1, 64, 62))
    assert rec.samples_until_packet == 320


@pytest.mark.parametrize("suffix", ["»", ")", "!", "ся", '»"'])
@pytest.mark.parametrize("next_word", [True, False])
def test_early_question_preserves_late_attached_pieces_and_incremental_text(tmp_path, suffix, next_word):
    rec = native_cpu.NativeCpuRecognizer(tmp_path)
    rec.tokenizer = _Pieces()
    rec.tokenizer.pieces += ("?", *suffix)
    rec.packet, rec._frame_ms, rec._samples = 64, 40, 16000
    rec.pending = np.empty((1, 64, 0), dtype=np.float32)
    rec.early_questions = True
    state = rec.state = native_cpu._DecoderState(tokens=[0, 1, 7], frames=[1, 2, 3], offset=8)
    chunks = [rec._advance(False)]
    assert chunks[0].text == "Привет?"
    for i in range(len(suffix)):
        state.tokens.append(8+i)
        state.frames.append(9+i)
        chunks.append(rec._advance(False))
    if next_word:
        state.tokens.extend([2, 3])
        state.frames.extend([12, 13])
        chunks.append(rec._advance(False))
    chunks.append(rec.finish())
    expected = "Привет?" + suffix + (" мир!" if next_word else "")
    emitted = [w for chunk in chunks for w in chunk.words]
    assert "".join(w.text for w in emitted) == expected.replace(" ", "")
    assert "".join(chunk.text for chunk in chunks) == state.published == expected
    assert len(emitted) == state.published_words
    assert emitted[1].start == pytest.approx(.36)
    assert all(a.end <= b.start for a, b in zip(emitted, emitted[1:]))
