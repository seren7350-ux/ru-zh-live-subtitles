from __future__ import annotations

import threading
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest

from live_subtitles.pipeline.base import (
    PipelinePrepareMetrics,
    PipelineTranslationError,
)
from live_subtitles.realtime.live_subtitles import LiveTerminalSession
from live_subtitles.realtime.segment_processor import (
    BACKLOG_MESSAGE,
    SegmentBacklogError,
    SegmentProcessor,
    SegmentProcessorError,
)
from live_subtitles.realtime.confirmed_speech import ConfirmedSpeech


def segment(index=0, *, seconds=1.):
    end = time.perf_counter()-0.2
    samples = round(16000*seconds)
    return ConfirmedSpeech(index*samples, (index+1)*samples, end-seconds, end, False, f"Russian {index}", 0.01)


class FakePipeline:
    def translate_text(self, text):
        return "Chinese " + text, SimpleNamespace(translation_seconds=0.02)


def test_translation_failure_preserves_source_and_audio_clock_and_drains_next():
    class FailsOnce(FakePipeline):
        def translate_text(self, text):
            if text == "Russian 10":
                raise PipelineTranslationError("generation failed")
            return super().translate_text(text)
    processor = SegmentProcessor(FailsOnce())
    processor.start()
    processor.enqueue(1, segment(10))
    processor.enqueue(2, segment(11))
    processor.finish()
    first, second = processor.results
    assert (first.start_seconds, first.end_seconds, first.russian_text) == (10, 11, "Russian 10")
    assert first.error_stage == "translation"
    assert second.succeeded and second.index == 2
    metrics = processor.metrics()
    assert metrics.queue_final_depth == metrics.abandoned_segments == 0
    assert metrics.failed_segments == metrics.successful_segments == 1
    assert metrics.p95_asr_seconds == metrics.median_asr_seconds == .01
    assert metrics.p95_translation_seconds == metrics.median_translation_seconds == .02


def test_latency_timestamps_and_metrics_use_one_monotonic_clock() -> None:
    processor = SegmentProcessor(FakePipeline(), queue_size=1)
    processor.start()
    processor.enqueue(1, segment())
    processor.finish()
    result = processor.results[0]

    assert result.segment_end_at <= result.emitted_at <= result.queued_at
    assert result.queued_at <= result.processing_started_at
    assert result.russian_ready_at == result.emitted_at <= result.chinese_ready_at  # type: ignore[operator]
    assert result.vad_release_latency_seconds == pytest.approx(
        result.emitted_at - result.segment_end_at
    )
    assert result.russian_latency_seconds == pytest.approx(
        result.russian_ready_at - result.segment_end_at  # type: ignore[operator]
    )
    assert result.chinese_latency_seconds == pytest.approx(
        result.chinese_ready_at - result.segment_end_at  # type: ignore[operator]
    )
    assert result.rtf == pytest.approx(
        result.processing_seconds / result.audio_duration_seconds
    )


def test_expired_shared_deadline_discards_late_translation_and_backlog():
    entered, release = threading.Event(), threading.Event()
    published = []

    class Pending(FakePipeline):
        def translate_text(self, text):
            entered.set()
            assert release.wait(5)
            return super().translate_text(text)

    processor = SegmentProcessor(Pending(), queue_size=2, join_timeout=30, on_result=published.append)
    processor.start()
    try:
        processor.enqueue(1, segment())
        assert entered.wait(2)
        processor.enqueue(2, segment(1))
        assert processor.metrics().abandoned_segments == 0
        processor.finish(deadline=time.monotonic() - 1)
        assert processor.metrics().abandoned_segments == 2
        assert "did not exit" in processor.fatal_error
        assert processor.fatal_event.is_set()
        assert not processor.metrics().worker_exited
    finally:
        release.set()
        processor.finish(deadline=time.monotonic() + 2)
    metrics = processor.metrics()
    assert metrics.worker_exited and metrics.queue_final_depth == 0
    assert metrics.dequeued_segments == 1 and metrics.successful_segments == 0
    assert metrics.abandoned_segments == 2 and not metrics.failed_segments and not metrics.skipped_segments
    assert not published and not processor.results


def test_unexpected_translation_exception_is_accounted_for_separately():
    class Fault(FakePipeline):
        def translate_text(self, text):
            raise RuntimeError("worker failure")

    processor = SegmentProcessor(Fault())
    processor.start()
    processor.enqueue(1, segment())
    processor.finish()
    metrics = processor.metrics()
    assert processor.fatal_error and metrics.worker_exited
    assert metrics.enqueued_segments == metrics.abandoned_segments == 1
    assert metrics.skipped_segments == metrics.failed_segments == metrics.successful_segments == 0


def test_metrics_are_readable_while_user_callback_is_blocked():
    entered, release = threading.Event(), threading.Event()

    def callback(_):
        entered.set()
        assert release.wait(3)

    processor = SegmentProcessor(FakePipeline(), on_result=callback)
    processor.start()
    try:
        processor.enqueue(1, segment())
        assert entered.wait(2)
        assert processor.metrics().successful_segments == len(processor.results) == 1
    finally:
        release.set()
        processor.finish()
    assert processor.fatal_error is None


def test_segment_queue_overflow_is_fatal_and_never_silently_drops() -> None:
    entered = threading.Event()
    release = threading.Event()

    class BlockingPipeline(FakePipeline):
        def translate_text(self, text: str) -> tuple[str, Any]:
            entered.set()
            assert release.wait(2.0)
            return super().translate_text(text)

    processor = SegmentProcessor(BlockingPipeline(), queue_size=1)
    processor.start()
    processor.enqueue(1, segment(0))
    assert entered.wait(1.0)
    processor.enqueue(2, segment(1))
    with pytest.raises(SegmentBacklogError, match=BACKLOG_MESSAGE):
        processor.enqueue(3, segment(2))
    assert processor.fatal_event.is_set()
    assert processor.fatal_error == BACKLOG_MESSAGE
    release.set()
    processor.finish()
    metrics = processor.metrics()
    assert metrics.backlog_failures == 1
    assert metrics.enqueued_segments == metrics.dequeued_segments == 2


@pytest.mark.parametrize("queue_size", [0, 33])
def test_segment_queue_bounds(queue_size: int) -> None:
    with pytest.raises(SegmentProcessorError, match="between 1 and 32"):
        SegmentProcessor(FakePipeline(), queue_size=queue_size)


class FakeVad:
    provider = "CPUExecutionProvider"
    load_seconds = 0.01
    session_creation_count = 0

    def __init__(self, tmp_path: Path) -> None:
        self.model_path = tmp_path / "silero.onnx"

    def prepare(self) -> None:
        self.session_creation_count = 1

    @staticmethod
    def reset() -> None:
        return None

    @staticmethod
    def speech_probability(_samples: np.ndarray) -> float:
        return 0.0


class FakeStream:
    def __init__(self) -> None:
        self.stopped = False
        self.closed = False

    def start(self) -> None:
        # A quiet device still delivers complete blocks.
        self.callback(np.zeros((512, 1), dtype=np.float32), 512, None, None)

    def stop(self) -> None:
        self.stopped = True

    def close(self) -> None:
        self.closed = True


class FakeSoundDevice:
    default = SimpleNamespace(device=(0, -1))

    def __init__(self) -> None:
        self.stream = FakeStream()

    @staticmethod
    def query_devices() -> list[dict[str, object]]:
        return [
            {
                "name": "Fake microphone",
                "max_input_channels": 1,
                "default_samplerate": 16_000,
            }
        ]

    @staticmethod
    def check_input_settings(**_kwargs: Any) -> None:
        return None

    def InputStream(self, **kwargs: Any) -> FakeStream:  # noqa: N802
        self.stream.callback = kwargs["callback"]
        return self.stream


class PreparedFakePipeline(FakePipeline):
    @staticmethod
    def segmenter(*, on_preview=None, **settings):
        from live_subtitles.realtime.upstream_segments import UpstreamSegmenter
        return UpstreamSegmenter(**settings)

    def __init__(self, order: list[str] | None = None) -> None:
        super().__init__()
        self.prepare_calls = 0
        self.order = order

    def prepare(self) -> PipelinePrepareMetrics:
        self.prepare_calls += 1
        if self.order is not None:
            self.order.append("models")
        return PipelinePrepareMetrics(0.1, 0.2, 0.3)


def test_live_terminal_ctrl_c_releases_microphone_and_both_workers(tmp_path: Path) -> None:
    sounddevice = FakeSoundDevice()
    pipeline = PreparedFakePipeline()

    def interrupt(_seconds: float) -> None:
        raise KeyboardInterrupt

    session = LiveTerminalSession(
        duration=0,
        pipeline=pipeline,  # type: ignore[arg-type]
        vad=FakeVad(tmp_path),
        sounddevice_module=sounddevice,
        sleeper=interrupt,
        join_timeout=1.0,
    )
    result = session.run()

    assert result.succeeded
    assert result.vad.stop_reason == "Ctrl+C"
    assert result.vad.metrics.worker_exited
    assert result.subtitle_metrics.worker_exited
    assert result.vad.metrics.microphone_closed
    assert sounddevice.stream.stopped and sounddevice.stream.closed
    assert pipeline.prepare_calls == 1


def test_live_terminal_duration_releases_microphone_and_workers(tmp_path: Path) -> None:
    sounddevice = FakeSoundDevice()
    result = LiveTerminalSession(
        duration=0.001,
        pipeline=PreparedFakePipeline(),  # type: ignore[arg-type]
        vad=FakeVad(tmp_path),
        sounddevice_module=sounddevice,
        join_timeout=1.0,
    ).run()
    assert result.succeeded
    assert result.vad.stop_reason == "duration elapsed"
    assert result.vad.metrics.captured_blocks == result.vad.metrics.processed_blocks == 1
    assert result.vad.metrics.microphone_closed
    assert result.vad.metrics.worker_exited
    assert result.subtitle_metrics.worker_exited


def test_shutdown_shares_vad_deadline_and_prioritizes_the_initial_failure(tmp_path, monkeypatch):
    session = LiveTerminalSession(pipeline=PreparedFakePipeline(), vad=FakeVad(tmp_path),
                                  sounddevice_module=FakeSoundDevice())
    deadline = time.monotonic() + 2
    seen = []

    def fail():
        session.vad_session.shutdown_deadline = deadline
        session.processor._fatal_error = "translation failure"
        return SimpleNamespace(errors=("VAD stopped after an external worker failure.",))

    finish = session.processor.finish

    def capture_deadline(*, deadline):
        seen.append(deadline)
        finish(deadline=deadline)

    monkeypatch.setattr(session.vad_session, "run", fail)
    monkeypatch.setattr(session.processor, "finish", capture_deadline)
    result = session.run()
    assert seen == [deadline] and result.errors[0] == "translation failure"
    assert result.subtitle_metrics.worker_exited


def test_live_terminal_public_stop_is_idempotent_and_prevents_microphone_open(
    tmp_path: Path,
) -> None:
    sounddevice = FakeSoundDevice()
    input_stream_calls = 0
    original_input_stream = sounddevice.InputStream

    def count_input_stream(**kwargs: Any) -> FakeStream:
        nonlocal input_stream_calls
        input_stream_calls += 1
        return original_input_stream(**kwargs)

    sounddevice.InputStream = count_input_stream  # type: ignore[method-assign]
    session = LiveTerminalSession(
        duration=0,
        pipeline=PreparedFakePipeline(),  # type: ignore[arg-type]
        vad=FakeVad(tmp_path),
        sounddevice_module=sounddevice,
        join_timeout=1.0,
    )
    session.request_stop("window closed")
    session.request_stop("duplicate")
    result = session.run()
    assert result.succeeded
    assert result.vad.stop_reason == "window closed"
    assert input_stream_calls == 0
    assert result.vad.metrics.microphone_closed
    assert result.vad.metrics.worker_exited
    assert result.subtitle_metrics.worker_exited


def test_prepare_order_finishes_before_microphone_start(tmp_path: Path) -> None:
    order: list[str] = []

    class OrderedVad(FakeVad):
        def validate_cache(self) -> Path:
            order.append("vad cache")
            return self.model_path

        def prepare(self) -> None:
            order.append("vad session")
            super().prepare()

    class OrderedSoundDevice(FakeSoundDevice):
        @staticmethod
        def check_input_settings(**_kwargs: Any) -> None:
            order.append("microphone check")

        def InputStream(self, **_kwargs: Any) -> FakeStream:  # noqa: N802
            order.append("microphone open")
            return super().InputStream(**_kwargs)

    session = LiveTerminalSession(
        duration=0.001,
        pipeline=PreparedFakePipeline(order),  # type: ignore[arg-type]
        vad=OrderedVad(tmp_path),
        sounddevice_module=OrderedSoundDevice(),
        join_timeout=1.0,
    )
    session.prepare()
    assert order == ["vad cache", "microphone check", "vad session", "models"]
    session.run()
    assert order[-1] == "microphone open"
