"""Near-real-time terminal subtitles from VAD-bounded microphone segments."""

from __future__ import annotations

from functools import partial
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from ..pipeline.base import PipelinePrepareMetrics
from ..pipeline.unified import UnifiedPipeline
from .confirmed_speech import ConfirmedSpeech
from .vad_model import SileroOnnxVad
from .live_vad import DEFAULT_QUEUE_SIZE, LiveVadResult, LiveVadSession
from .segment_processor import (
    DEFAULT_SEGMENT_QUEUE_SIZE,
    LiveSubtitleResult,
    SegmentProcessor,
    SegmentProcessorMetrics,
)


@dataclass(frozen=True)
class LiveTerminalResult:
    vad: LiveVadResult
    subtitles: tuple[LiveSubtitleResult, ...]
    subtitle_metrics: SegmentProcessorMetrics
    prepare_metrics: PipelinePrepareMetrics
    errors: tuple[str, ...]

    @property
    def succeeded(self) -> bool:
        return not self.errors


class LiveTerminalSession:
    """Own one VAD session, one segment queue, and one serial model pipeline."""

    def __init__(
        self,
        *,
        device_index: int | None = None,
        duration: float = 0.0,
        audio_queue_size: int = DEFAULT_QUEUE_SIZE,
        segment_queue_size: int = DEFAULT_SEGMENT_QUEUE_SIZE,
        skip_on_segment_backlog: bool = False,
        threshold: float = 0.5,
        negative_threshold: float = 0.35,
        min_silence_ms: int = 600,
        speech_pad_ms: int = 100,
        pre_roll_ms: int = 250,
        min_segment_ms: int = 300,
        max_segment_seconds: float = 15.0,
        glossary: Path | None = None,
        on_result: Callable[[LiveSubtitleResult], None] | None = None,
        on_clause: Callable[[int, str, float], None] | None = None,
        on_confirmed: Callable[[int, ConfirmedSpeech], None] | None = None,
        on_skipped: Callable[[int], None] | None = None,
        on_preview: Callable[[str], None] | None = None,
        pretranslate: bool = False,
        smart_segments: bool = False,
        retain_results: bool = True,
        on_listening: Callable[[], None] | None = None,
        pipeline: UnifiedPipeline | None = None,
        vad: Any | None = None,
        sounddevice_module: Any | None = None,
        clock: Callable[[], float] = time.perf_counter,
        sleeper: Callable[[float], None] = time.sleep,
        join_timeout: float = 30.0,
    ) -> None:
        self._fatal_event = threading.Event()
        self.pipeline = pipeline or UnifiedPipeline(glossary=glossary,
                                                    cpu_prompt_cache=smart_segments and pretranslate)
        self.processor = SegmentProcessor(
            self.pipeline,
            queue_size=segment_queue_size,
            skip_on_backlog=skip_on_segment_backlog,
            smart_segments=smart_segments,
            fatal_event=self._fatal_event,
            on_result=on_result,
            on_clause=on_clause,
            on_confirmed=on_confirmed,
            on_skipped=on_skipped,
            retain_results=retain_results,
            clock=clock,
            join_timeout=join_timeout,
        )
        self.vad_session = LiveVadSession(
            retain_segments=False,
            device_index=device_index,
            duration=duration,
            queue_size=audio_queue_size,
            threshold=threshold,
            negative_threshold=negative_threshold,
            min_silence_ms=min_silence_ms,
            speech_pad_ms=speech_pad_ms,
            pre_roll_ms=pre_roll_ms,
            min_segment_ms=min_segment_ms,
            max_segment_seconds=max_segment_seconds,
            vad=vad if vad is not None else SileroOnnxVad(self.pipeline.directory / "vad" / "silero_vad.onnx"),
            segmenter_factory=partial(self.pipeline.segmenter, on_preview=on_preview,
                                      **({"smart_segments": True} if smart_segments else {}),
                                      **({"on_prediction": self.processor.pretranslate}
                                         if pretranslate and smart_segments else {}),
                                      **({"on_pause": self.processor.pretranslate} if pretranslate else {})),
            sounddevice_module=sounddevice_module,
            clock=clock,
            sleeper=sleeper,
            join_timeout=join_timeout,
            on_confirmed=self.processor.enqueue,
            on_listening=on_listening,
            external_fatal_event=self._fatal_event,
        )
        self._prepare_metrics: PipelinePrepareMetrics | None = None
        self.preparation_progress: Callable[[str], None] | None = None

    def request_stop(self, reason: str = "user requested stop") -> None:
        """Request a normal, idempotent stop without blocking the caller."""

        self.vad_session.request_stop(reason)

    def prepare(self) -> PipelinePrepareMetrics:
        """Validate VAD/device first, then preload ASR and translation exactly once."""

        if self.preparation_progress and self._prepare_metrics is None:
            self.preparation_progress("voice detection (VAD)")
        self.vad_session.prepare()
        if self._prepare_metrics is None:
            self._prepare_metrics = (self.pipeline.prepare(self.preparation_progress)
                                     if self.preparation_progress else self.pipeline.prepare())
        return self._prepare_metrics

    def run(self) -> LiveTerminalResult:
        prepare_metrics = self.prepare()
        self.processor.start()
        try:
            vad_result = self.vad_session.run()
        finally:
            self.processor.finish(deadline=self.vad_session.shutdown_deadline)
        errors = list(vad_result.errors)
        if self.processor.fatal_error and self.processor.fatal_error not in "\n".join(errors):
            errors.insert(0, self.processor.fatal_error)
        return LiveTerminalResult(
            vad=vad_result,
            subtitles=self.processor.results,
            subtitle_metrics=self.processor.metrics(),
            prepare_metrics=prepare_metrics,
            errors=tuple(errors),
        )
