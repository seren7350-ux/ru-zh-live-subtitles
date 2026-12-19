from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from live_subtitles.realtime.upstream_segments import UpstreamSegmenter


CHUNK = np.full(512, 0.1, dtype=np.float32)


def segmenter(**overrides: object) -> UpstreamSegmenter:
    settings: dict[str, object] = {
        "min_silence_ms": 64,
        "speech_pad_ms": 32,
        "pre_roll_ms": 64,
        "min_segment_ms": 64,
        "max_segment_seconds": 5.0,
    }
    settings.update(overrides)
    return UpstreamSegmenter(**settings)  # type: ignore[arg-type]


def feed(vad: UpstreamSegmenter, probabilities: list[float]) -> list[object]:
    results: list[object] = []
    for index, probability in enumerate(probabilities):
        results.extend(vad.process(CHUNK, probability, index * 0.032))
    return results


def test_silence_produces_no_segment() -> None:
    vad = segmenter()
    assert feed(vad, [0.0] * 10) == []
    assert vad.flush() == ()


def test_one_utterance_preserves_pre_roll_and_padding() -> None:
    vad = segmenter()
    results = feed(vad, [0.0, 0.0, 0.8, 0.8, 0.8, 0.0, 0.0, 0.0])
    assert len(results) == 1
    result = results[0]
    assert result.start_sample == 0
    assert result.end_sample == 3072
    assert result.samples.size == 3072
    assert result.forced_split is False


def test_short_noise_is_ignored() -> None:
    vad = segmenter(min_segment_ms=64, pre_roll_ms=0, speech_pad_ms=0)
    assert feed(vad, [0.0, 0.8, 0.0, 0.0, 0.0]) == []
    assert vad.ignored_short_segments == 1


def test_two_utterances_preserve_order() -> None:
    vad = segmenter()
    results = feed(vad, [0.0, 0.8, 0.8, 0.0, 0.0, 0.0, 0.8, 0.8, 0.0, 0.0, 0.0])
    assert len(results) == 2
    assert results[0].start_sample < results[1].start_sample
    assert results[0].end_sample <= results[1].start_sample


def test_middle_hysteresis_does_not_start_silence() -> None:
    vad = segmenter()
    results = feed(vad, [0.8, 0.8, 0.4, 0.4, 0.8, 0.0, 0.0, 0.0])
    assert len(results) == 1
    assert results[0].end_sample == 3072


def test_middle_hysteresis_extends_the_current_speech_boundary() -> None:
    vad = segmenter()
    results = feed(vad, [0.8, 0.8, 0.4, 0.4, 0.0, 0.0, 0.0])
    assert len(results) == 1
    assert results[0].end_sample == 2560


@pytest.mark.parametrize("padding", [0, 100])
def test_dip_before_sustained_soft_speech_does_not_backdate_the_cut(padding):
    vad = segmenter(min_silence_ms=600, speech_pad_ms=padding, pre_roll_ms=250)
    speech = [0.9] * 10 + [0.1] + [0.4] * 21
    assert not feed(vad, speech + [0.1])
    cue, = feed(vad, [0.1] * 19)
    assert cue.end_sample == len(speech) * 512 + padding * 16
    feed(vad, [0.9] * 4)
    following, = vad.flush()
    assert following.start_sample >= cue.end_sample


@pytest.mark.parametrize("position", [1, 3])
def test_isolated_ambiguous_frame_preserves_the_normal_pause(position):
    vad = segmenter(min_silence_ms=128, speech_pad_ms=96)
    pause = [0.1] * 5
    pause[position] = 0.4
    cue, = feed(vad, [0.9] * 4 + pause)
    assert cue.end_sample == 7 * 512


@pytest.mark.parametrize("resumed", [[.5], [.35, .1, .35], [.4, .4]])
def test_strong_or_accumulated_soft_speech_cancels_only_its_own_pause(resumed):
    vad = segmenter(min_silence_ms=128, speech_pad_ms=32)
    before = [0.9] * 4 + [.1] + resumed
    assert not feed(vad, before)
    assert vad.endpoint.temp_end == 0
    cue, = feed(vad, [.1, .1, .4, .1, .1])
    assert cue.end_sample == (len(before) + 1) * 512


def test_late_isolated_spike_does_not_merge_two_sentences():
    vad = segmenter(min_silence_ms=600, speech_pad_ms=100, pre_roll_ms=250)
    pause = [.1] * 24
    pause[8] = .48
    first, = feed(vad, [.9] * 10 + pause + [.9] * 8)
    second, = vad.flush()
    assert first.end_sample == 10 * 512 + 1600
    assert second.start_sample >= first.end_sample


def test_audio_segment_does_not_freeze_or_share_input():
    from live_subtitles.realtime.segmenter import AudioSegment

    source = CHUNK.copy()
    segment = AudioSegment(source, 0, 512, 0., .032, False)
    source[:] = 0
    assert not segment.samples.flags.writeable
    np.testing.assert_array_equal(segment.samples, CHUNK)


def test_maximum_length_forces_split_and_keeps_following_audio() -> None:
    vad = segmenter(
        pre_roll_ms=32,
        min_segment_ms=32,
        max_segment_seconds=0.096,
    )
    results = feed(vad, [0.8, 0.8, 0.8, 0.8])
    results.extend(vad.flush())
    assert len(results) == 2
    assert results[0].forced_split is True
    assert results[1].forced_split is False
    assert results[0].end_sample >= results[1].start_sample


def test_flush_finishes_active_speech() -> None:
    vad = segmenter()
    assert feed(vad, [0.0, 0.8, 0.8]) == []
    flushed = vad.flush()
    assert len(flushed) == 1
    assert flushed[0].end_sample == 1536


def test_long_sentence_releases_in_short_pause_without_repeating_audio() -> None:
    vad = segmenter(max_segment_seconds=1, min_silence_ms=600)
    # Include the chunk index in the signal to check both sides of the seam.
    probabilities = [0.9] * 24 + [0.1] * 4 + [0.9] * 12
    source = np.repeat(np.arange(len(probabilities), dtype=np.float32), 512)
    emitted = []
    for index, probability in enumerate(probabilities):
        offset = index * 512
        emitted.extend(vad.process(source[offset:offset + 512], probability, offset / 16_000))
        if index == 27:
            assert not emitted  # Wait for a confirmed endpoint or a forced valley cut.
    first, second = [*emitted, *vad.flush()]
    assert first.forced_split and not second.forced_split
    assert first.end_sample <= second.start_sample
    assert first.end_sample >= 24 * 512
    assert second.start_sample <= 28 * 512
    for part in (first, second):
        np.testing.assert_array_equal(part.samples, source[part.start_sample:part.end_sample])


def test_short_pause_early_in_sentence_keeps_context() -> None:
    vad = segmenter(max_segment_seconds=2, min_silence_ms=600)
    assert feed(vad, [0.9] * 10 + [0.1] * 4 + [0.9] * 3) == []
    assert len(vad.flush()) == 1


@pytest.mark.parametrize(("tail", "resumes"), [
    ([], False),
    ([0.1] * 23, False),
    ([0.1] * 3 + [0.9] * 12, True),
])
def test_pause_at_duration_limit_preserves_context_only_if_speech_resumes(tail, resumes):
    vad = segmenter(pre_roll_ms=32, min_silence_ms=600, min_segment_ms=300, max_segment_seconds=1.024)
    pause = [0.14, 0.09, 0.07, 0.03, 0.04, 0.07, 0.08, 0.1, 0.14]
    parts = feed(vad, [0.95] * 23 + pause + tail)
    parts.extend(vad.flush())
    expected = [(0, 27)]
    if resumes:
        expected.append((27, 47))
    assert [(p.start_sample, p.end_sample) for p in parts] == [(a * 512, b * 512) for a, b in expected]


def test_short_noise_after_a_split_pause_does_not_inherit_the_previous_utterance():
    vad = segmenter(min_silence_ms=600, min_segment_ms=300, speech_pad_ms=100, max_segment_seconds=1.024)
    # A lecture produced a false word from 128 ms of quiet, a 64 ms burst
    # and 100 ms of padding. The entire 292 ms clip is below the minimum.
    pause = [0.14, 0.09, 0.07, 0.03, 0.04, 0.07, 0.08, 0.1]
    parts = feed(vad, [0.95] * 24 + pause + [0.77, 0.47] + [0.1] * 23)
    parts.extend(vad.flush())
    assert len(parts) == 1 and parts[0].forced_split
    assert vad.ignored_short_segments == 1


def test_large_preroll_cannot_consume_whole_next_hard_split() -> None:
    vad = segmenter(max_segment_seconds=0.256, pre_roll_ms=500)
    emitted = feed(vad, [0.9] * 24)
    assert len(emitted) > 1
    for first, second in zip(emitted, emitted[1:]):
        assert second.end_sample - first.end_sample >= 4 * 512


@pytest.mark.parametrize("maximum", [0.1, float("nan"), float("inf")])
def test_impossible_length_limits_fail_before_capture(maximum):
    with pytest.raises(ValueError, match="Maximum segment duration"):
        segmenter(min_segment_ms=300, max_segment_seconds=maximum)


def test_duration_cap_never_discards_a_valley_or_the_short_tail_of_continuous_speech():
    vad = segmenter(max_segment_seconds=1, min_segment_ms=650, pre_roll_ms=0)
    # A valley too early to publish, then a lower-confidence continuation
    # on the hard seam, then a final syllable shorter than the noise floor.
    probabilities = [.95]*10 + [.36]*3 + [.95]*19 + [.4]*4 + [.8]*30
    source = np.arange(len(probabilities)*512, dtype=np.float32)
    parts = []
    for i, confidence in enumerate(probabilities):
        parts.extend(vad.process(source[i*512:(i+1)*512], confidence, i*.032))
    parts.extend(vad.flush())
    assert len(parts) >= 3 and not vad.ignored_short_segments
    np.testing.assert_array_equal(np.concatenate([s.samples for s in parts]), source)
    for left, right in zip(parts, parts[1:]):
        assert left.end_sample == right.start_sample


def test_silence_never_becomes_a_separate_forced_caption():
    vad = segmenter(max_segment_seconds=.096, pre_roll_ms=5000, min_segment_ms=32, min_silence_ms=600)
    parts = feed(vad, [0.]*180 + [.9]*4 + [0.]*400)
    parts.extend(vad.flush())
    assert parts
    assert all(s.end_sample > 180*512 and s.start_sample < 184*512 for s in parts)
    assert all(len(s.samples) <= 3*512 for s in parts)


def test_new_session_has_no_previous_stream_state() -> None:
    vad = segmenter()
    feed(vad, [0.8, 0.8])
    vad = segmenter()
    assert vad.flush() == ()
    assert vad.ignored_short_segments == 0


def test_audio_segment_samples_are_read_only() -> None:
    vad = segmenter()
    result = feed(vad, [0.8, 0.8, 0.0, 0.0, 0.0])[0]
    with pytest.raises(ValueError):
        result.samples[0] = 1.0


def test_segmenter_source_has_no_external_runtime_dependency() -> None:
    source = (
        Path(__file__).parents[1]
        / "src"
        / "live_subtitles"
        / "realtime"
        / "upstream_segments.py"
    ).read_text(encoding="utf-8")
    assert "sounddevice" not in source
    assert "torch" not in source
    assert "silero_vad" not in source
