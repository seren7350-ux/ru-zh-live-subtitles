"""Bounded translation worker for confirmed Russian subtitles."""

from __future__ import annotations

import threading
import time
from collections import deque
from dataclasses import dataclass
from typing import TYPE_CHECKING, Callable

from ..diagnostic_logging import diagnostic_logger, sanitize_diagnostic_text
from ..pipeline.base import PipelineTranslationError
from ..translation.streaming import Continuation
if TYPE_CHECKING:
    from ..pipeline.unified import UnifiedPipeline
    from ..translation.base import TranslationMetrics
from .metrics import TimingAccumulator
from .confirmed_speech import ConfirmedSpeech
from .semantic import introduces_examples
from .vad_model import SAMPLE_RATE

DEFAULT_SEGMENT_QUEUE_SIZE = 8
MIN_SEGMENT_QUEUE_SIZE = 1
MAX_SEGMENT_QUEUE_SIZE = 32
BACKLOG_MESSAGE = "字幕处理积压，完整语音片段无法入队"


class SegmentProcessorError(RuntimeError):
    """Raised when live subtitle infrastructure cannot continue safely."""


class SegmentBacklogError(SegmentProcessorError):
    """Raised when a complete segment would be lost at the queue boundary."""


@dataclass(frozen=True)
class QueuedSegment:
    index: int
    segment: ConfirmedSpeech
    emitted_at: float
    queued_at: float


@dataclass(frozen=True)
class _Prediction:
    index: int
    source: str
    priority: int
    started_at: float | None


@dataclass(frozen=True)
class LiveSubtitleResult:
    index: int
    segment_start_at: float
    segment_end_at: float
    emitted_at: float
    queued_at: float
    processing_started_at: float
    russian_ready_at: float | None
    chinese_ready_at: float | None
    audio_duration_seconds: float
    queue_wait_seconds: float
    asr_seconds: float | None
    translation_seconds: float | None
    processing_seconds: float
    rtf: float | None
    vad_release_latency_seconds: float
    russian_latency_seconds: float | None
    chinese_latency_seconds: float | None
    russian_text: str
    chinese_text: str
    succeeded: bool
    error_stage: str | None
    error: str | None
    # Audio sample positions relative to capture start, including initial silence.
    start_seconds: float | None = None
    end_seconds: float | None = None
    first_clause_at: float | None = None
    clause_matches: bool | None = None


@dataclass(frozen=True)
class SegmentProcessorMetrics:
    queue_capacity: int
    enqueued_segments: int
    dequeued_segments: int
    queue_high_watermark: int
    queue_final_depth: int
    backlog_failures: int
    successful_segments: int
    failed_segments: int
    average_queue_wait_seconds: float
    median_queue_wait_seconds: float
    p95_queue_wait_seconds: float
    average_processing_seconds: float
    median_processing_seconds: float
    p95_processing_seconds: float
    average_rtf: float
    median_rtf: float
    p95_rtf: float
    average_russian_latency_seconds: float
    median_russian_latency_seconds: float
    p95_russian_latency_seconds: float
    average_chinese_latency_seconds: float
    median_chinese_latency_seconds: float
    p95_chinese_latency_seconds: float
    retained_results: int
    worker_exited: bool
    skipped_segments: int = 0
    pretranslations: int = 0
    pretranslation_hits: int = 0
    abandoned_segments: int = 0
    median_asr_seconds: float = 0.
    p95_asr_seconds: float = 0.
    median_translation_seconds: float = 0.
    p95_translation_seconds: float = 0.
    prefills: int = 0


class SegmentProcessor:
    """Translate confirmed speech in order and record its delivery latency."""

    def __init__(
        self,
        pipeline: UnifiedPipeline,
        *,
        queue_size: int = DEFAULT_SEGMENT_QUEUE_SIZE,
        skip_on_backlog: bool = False,
        smart_segments: bool = False,
        fatal_event: threading.Event | None = None,
        on_result: Callable[[LiveSubtitleResult], None] | None = None,
        on_clause: Callable[[int, str, float], None] | None = None,
        on_confirmed: Callable[[int, ConfirmedSpeech], None] | None = None,
        on_skipped: Callable[[int], None] | None = None,
        retain_results: bool = True,
        clock: Callable[[], float] = time.perf_counter,
        join_timeout: float = 30.0,
    ) -> None:
        if not MIN_SEGMENT_QUEUE_SIZE <= queue_size <= MAX_SEGMENT_QUEUE_SIZE:
            raise SegmentProcessorError(
                f"Segment queue size must be between {MIN_SEGMENT_QUEUE_SIZE} and "
                f"{MAX_SEGMENT_QUEUE_SIZE}."
            )
        if not 0 < join_timeout <= threading.TIMEOUT_MAX:
            raise SegmentProcessorError("Segment worker join timeout must be greater than zero.")
        self.pipeline = pipeline
        self.queue_size = queue_size
        self.skip_on_backlog = skip_on_backlog
        self.smart_segments = smart_segments
        self._previous: tuple[int, float, str] | None = None
        self._link: Continuation | None = None
        self.fatal_event = fatal_event or threading.Event()
        self.on_result = on_result
        self.on_clause = on_clause
        self._clock = clock
        self.join_timeout = join_timeout
        self._pending: deque[QueuedSegment] = deque()
        self._available = threading.Condition()
        self._thread: threading.Thread | None = None
        self._worker_exited = threading.Event()
        self.on_confirmed = on_confirmed
        self._candidate: _Prediction | None = None
        self._pretranslations = self._hits = 0
        self._prefills = 0
        self._cached: tuple[tuple, str, TranslationMetrics] | None = None
        self._alternate: tuple[tuple, str, TranslationMetrics] | None = None
        self.on_skipped = on_skipped
        self._accepting = False
        self._abandoned = False
        self._fatal_error: str | None = None
        # Keep the caption through result callbacks so errors can redact it.
        self._active_sensitive_text: tuple[str, ...] = ()
        self._results: deque[LiveSubtitleResult] = deque(maxlen=8_192 if retain_results else 0)
        self._successful = 0
        self._failed = 0
        self._enqueued = 0
        self._dequeued = 0
        self._high_watermark = 0
        self._backlog_failures = 0
        self._skipped_segments = 0
        self._queue_waits = TimingAccumulator()
        self._processing_times = TimingAccumulator()
        self._asr_times = TimingAccumulator()
        self._translation_times = TimingAccumulator()
        self._rtfs = TimingAccumulator()
        self._russian_latencies = TimingAccumulator()
        self._chinese_latencies = TimingAccumulator()

    @property
    def pretranslation_hits(self) -> int:
        with self._available:
            return self._hits

    @property
    def results(self) -> tuple[LiveSubtitleResult, ...]:
        with self._available:
            return tuple(self._results)

    @property
    def fatal_error(self) -> str | None:
        return self._fatal_error

    def start(self) -> None:
        if self._thread is not None:
            raise SegmentProcessorError("Segment worker has already been started.")
        self._accepting = True
        self._thread = threading.Thread(
            target=self._worker,
            name="live-subtitle-worker",
            daemon=True,
        )
        self._thread.start()

    def pretranslate(self, source: str, *, priority: int = 1, started_at: float | None = None) -> None:
        """One replaceable idle slot. Confirmations always win the next dispatch."""
        if priority not in (1, 2, 3):
            raise ValueError("Prediction priority must be 1, 2 or 3")
        with self._available:
            if not source or not self._accepting or self._pending:
                self._candidate = None
            elif self._candidate is None or priority <= self._candidate.priority:
                self._candidate = _Prediction(self._enqueued + 1, source, priority, started_at)
                self._available.notify()

    def _context(self, index: int, source: str, at: float | None = None) -> str:
        """Only a neighboring confirmed source may disambiguate a short fragment."""
        if not self._previous or self._previous[0] != index - 1:
            return ""
        _, end, previous = self._previous
        if (self._clock() if at is None else at) - end > 8.:
            return ""
        translator = getattr(self.pipeline, "translator", None)
        use_background = getattr(translator, "uses_background", None)
        if use_background and use_background(source, previous) is True:
            return previous
        # A question with its own lead-in already provides local context.
        # Supplying another clause can make the model repeat it as an answer.
        if (source.endswith("?") and len(source.split()) <= 6
                and not any(mark in source[:-1] for mark in ",.;:?!…")):
            return previous
        lead = source.casefold()
        if previous.endswith(":") and lead.startswith("что "):
            return previous
        if previous.endswith(","):
            if lead.startswith(("потому что ", "поэтому ", "значит,", "и, соответственно,",
                                "как обычно,", "как всегда,", "как правило,")):
                return previous
            if lead.startswith("как ") and introduces_examples(previous.split()):
                return previous
        return ""

    def _linked_pair(self, index: int, source: str, at: float | None) -> Continuation | None:
        if (self._link and at is not None and self._previous and self._previous[0] == index - 1
                and at == self._previous[1] and self._link.accepts(source)):
            return self._link
        return None

    def _prediction_key(self, index: int, source: str, previous: str,
                        link: Continuation | None = None) -> tuple:
        # Source and confirmed context determine a deterministic hint plan.
        # A vocabulary swap, lesson change or backend restart also changes it.
        translator = getattr(self.pipeline, "translator", None)
        profile = getattr(translator, "prediction_key", None)
        return index, source, previous, profile, getattr(translator, "actual_device", None), link

    def _lookup(self, key: tuple) -> tuple[str, TranslationMetrics] | None:
        # At most two hypotheses for *one* pending cue. A pause can revise
        # punctuation or extend a prefix which is then confirmed unchanged.
        for item in (self._cached, self._alternate):
            if item is not None and item[0] == key:
                return item[1], item[2]
        return None

    def _pretranslate(self, index: int, source: str, started_at: float | None = None) -> None:
        translator = self.pipeline.translator
        if not translator:
            return
        previous = self._context(index, source, started_at)
        link = self._linked_pair(index, source, started_at)
        options = {"continuation": link} if link else {}
        self._active_sensitive_text = (source, previous, link.source, link.target) if link else (source, previous)
        if translator.actual_device == "cpu":
            prefill = getattr(translator, "prefill", None)
            if prefill and self.smart_segments:
                with self._available:
                    if self._pending or not self._accepting:
                        return
                if prefill(source, previous, **options):
                    with self._available:
                        self._prefills += 1
            return
        key = self._prediction_key(index, source, previous, link)
        if self._lookup(key) is not None:
            return
        with self._available:
            self._pretranslations += 1
        try:
            context = {"previous": previous} if previous else {}
            text, metrics = self.pipeline.translate_text(source, speculative=True, **context, **options)
        except PipelineTranslationError:
            return
        if key == self._prediction_key(index, source, previous, link):
            self._alternate = self._cached
            self._cached = key, text, metrics

    def enqueue(self, vad_index: int, segment: ConfirmedSpeech) -> None:
        """Put one complete immutable segment without blocking the VAD worker."""

        if not self._accepting:
            raise SegmentProcessorError("Segment worker is not accepting speech segments.")
        emitted_at = self._clock()
        if self.on_confirmed is not None:
            self.on_confirmed(vad_index, segment)
        item = QueuedSegment(vad_index, segment, emitted_at, self._clock())
        skipped = None
        with self._available:
            if not self._accepting:
                raise SegmentProcessorError("Translation stopped before this source could be queued.")
            if len(self._pending) == self.queue_size:
                if not self.skip_on_backlog:
                    self._backlog_failures += 1
                    self._fatal_error = BACKLOG_MESSAGE
                    self.fatal_event.set()
                    raise SegmentBacklogError(BACKLOG_MESSAGE)
                skipped = self._pending.popleft().index
                self._skipped_segments += 1
            self._candidate = None
            self._pending.append(item)
            self._enqueued += 1
            self._high_watermark = max(self._high_watermark, len(self._pending))
            self._available.notify()
        if skipped is not None:
            diagnostic_logger().warning("Skipped queued translation; segment=%d", skipped)
            if self.on_skipped is not None:
                self.on_skipped(skipped)

    def _process(self, item: QueuedSegment) -> LiveSubtitleResult:
        processing_started = self._clock()
        segment = item.segment
        russian_text = segment.russian_text
        error: str | None
        previous = self._context(item.index, russian_text, segment.started_at)
        link = self._linked_pair(item.index, russian_text, segment.started_at)
        self._link = None
        self._active_sensitive_text = (russian_text, previous)
        if link:
            self._active_sensitive_text += (link.source, link.target)
        diagnostic_logger().info("Translation stage started; segment=%d", item.index)
        cached = self._lookup(self._prediction_key(item.index, russian_text, previous, link))
        self._cached = self._alternate = None
        first_clause = ""
        first_clause_at = None

        def publish(text: str) -> None:
            nonlocal first_clause, first_clause_at
            if first_clause or not text or not self.on_clause or self._abandoned:
                return
            first_clause, first_clause_at = text, self._clock()
            self._active_sensitive_text += (text,)
            self.on_clause(item.index, text, first_clause_at)

        try:
            if cached:
                with self._available:
                    self._hits += 1
                chinese_text, translation_metrics = cached
            else:
                options = {"continuation": link} if link else {}
                if self.on_clause is not None and self.smart_segments:
                    chinese_text, translation_metrics = self.pipeline.translate_text(
                        russian_text, previous=previous, on_clause=publish, **options,
                    )
                else:
                    context = {"previous": previous} if previous else {}
                    chinese_text, translation_metrics = self.pipeline.translate_text(russian_text, **context, **options)
        except PipelineTranslationError as exc:
            diagnostic_logger().exception(
                "Translation stage failed; segment=%d", item.index,
                extra={"sensitive_text": self._active_sensitive_text},
            )
            finished = self._clock()
            error = sanitize_diagnostic_text(exc, sensitive_text=self._active_sensitive_text)
            chinese_text = ""
            translation_seconds = None
        else:
            if self.smart_segments:
                self._previous = item.index, segment.ended_at, russian_text
                # One hop only. A translation conditioned on an earlier
                # answer cannot act as another assistant prefix.
                if segment.joins_next and not segment.forced_split and link is None:
                    self._link = Continuation(russian_text, chinese_text)
            self._active_sensitive_text = (russian_text, chinese_text)
            finished = self._clock()
            error = None
            translation_seconds = float(translation_metrics.translation_seconds)
            diagnostic_logger().info(
                "Translation stage finished; segment=%d; elapsed_seconds=%.3f",
                item.index, translation_seconds,
            )
        processing = max(0.0, finished - processing_started)
        duration = segment.duration_seconds
        source_latency = max(0.0, item.emitted_at - segment.ended_at)
        return LiveSubtitleResult(
            index=item.index,
            segment_start_at=segment.started_at,
            segment_end_at=segment.ended_at,
            emitted_at=item.emitted_at,
            queued_at=item.queued_at,
            processing_started_at=processing_started,
            russian_ready_at=item.emitted_at,
            chinese_ready_at=finished if error is None else None,
            audio_duration_seconds=duration,
            queue_wait_seconds=max(0.0, processing_started - item.queued_at),
            asr_seconds=segment.asr_seconds,
            translation_seconds=translation_seconds,
            processing_seconds=processing,
            rtf=processing / duration if duration > 0 else None,
            vad_release_latency_seconds=source_latency,
            russian_latency_seconds=source_latency,
            chinese_latency_seconds=max(0.0, finished - segment.ended_at) if error is None else None,
            russian_text=russian_text,
            chinese_text=chinese_text,
            succeeded=error is None,
            error_stage="translation" if error is not None else None,
            error=error,
            start_seconds=segment.start_sample / SAMPLE_RATE,
            end_seconds=segment.end_sample / SAMPLE_RATE,
            first_clause_at=first_clause_at,
            clause_matches=chinese_text.startswith(first_clause) if first_clause else None,
        )

    def _record_result(self, result: LiveSubtitleResult) -> None:
        with self._available:
            if self._abandoned:
                return
            self._record_metrics(result)
        if self.on_result is not None:
            self.on_result(result)

    def _record_metrics(self, result: LiveSubtitleResult) -> None:
        self._results.append(result)
        if result.succeeded:
            self._successful += 1
        else:
            self._failed += 1
        self._queue_waits.add(result.queue_wait_seconds)
        self._processing_times.add(result.processing_seconds)
        if result.asr_seconds is not None:
            self._asr_times.add(result.asr_seconds)
        if result.translation_seconds is not None:
            # Includes inference done in advance for successful predictions.
            self._translation_times.add(result.translation_seconds)
        if result.rtf is not None:
            self._rtfs.add(result.rtf)
        if result.russian_latency_seconds is not None:
            self._russian_latencies.add(result.russian_latency_seconds)
        if result.chinese_latency_seconds is not None:
            self._chinese_latencies.add(result.chinese_latency_seconds)

    def _worker(self) -> None:
        diagnostic_logger().info("Subtitle processing worker started")
        poll_runtime = getattr(self.pipeline, "poll_runtime", None)

        def ready() -> bool:
            return bool(self._pending) or self._candidate is not None or not self._accepting

        try:
            while True:
                self._active_sensitive_text = ()
                with self._available:
                    self._available.wait_for(ready, timeout=1.0 if poll_runtime else None)
                    item = self._pending.popleft() if self._pending else None
                    if item is not None:
                        self._dequeued += 1
                    elif not self._accepting:
                        return
                    candidate, self._candidate = self._candidate, None
                if item is None:
                    if candidate is not None:
                        self._pretranslate(candidate.index, candidate.source, candidate.started_at)
                    elif poll_runtime:
                        # Never hold the VAD queue lock while talking to the backend.
                        poll_runtime()
                    continue
                result = self._process(item)
                self._record_result(result)
        except Exception as exc:
            self.fatal_event.set()
            with self._available:
                self._accepting = False
                self._abandoned = True
                self._pending.clear()
            diagnostic_logger().exception(
                "Subtitle processing worker failed; processed_segments=%d", self._dequeued,
                extra={"sensitive_text": self._active_sensitive_text},
            )
            self._fatal_error = self._fatal_error or sanitize_diagnostic_text(
                f"Subtitle processing worker failed ({type(exc).__name__}): {exc}",
                sensitive_text=self._active_sensitive_text,
            )
        finally:
            self._active_sensitive_text = ()
            self._cached = self._alternate = None
            self._previous = None
            self._link = None
            self._worker_exited.set()
            diagnostic_logger().info(
                "Subtitle processing worker exited; reason=%s; processed_segments=%d",
                "infrastructure error" if self._fatal_error else "stop signal",
                self._dequeued,
            )

    def finish(self, *, deadline: float | None = None) -> None:
        """Stop accepting, drain complete segments, and join the worker."""

        with self._available:
            self._accepting = False
            self._candidate = None
            self._available.notify()
        thread = self._thread
        if thread is None:
            return
        remaining = self.join_timeout if deadline is None else max(0.0, deadline - time.monotonic())
        thread.join(remaining)
        if thread.is_alive():
            self._fatal_error = self._fatal_error or (
                f"Subtitle processing worker did not exit within {self.join_timeout:g} seconds."
            )
            self.fatal_event.set()
            with self._available:
                self._abandoned = True
                self._pending.clear()

    def metrics(self) -> SegmentProcessorMetrics:
        with self._available:
            return self._metrics_snapshot()

    def _metrics_snapshot(self) -> SegmentProcessorMetrics:
        _, queue_average, queue_median, queue_p95, _ = self._queue_waits.summary()
        _, processing_average, processing_median, processing_p95, _ = (
            self._processing_times.summary()
        )
        _, rtf_average, rtf_median, rtf_p95, _ = self._rtfs.summary()
        _, russian_average, russian_median, russian_p95, _ = (
            self._russian_latencies.summary()
        )
        _, chinese_average, chinese_median, chinese_p95, _ = (
            self._chinese_latencies.summary()
        )
        _, _, asr_median, asr_p95, _ = self._asr_times.summary()
        _, _, mt_median, mt_p95, _ = self._translation_times.summary()
        # A fatal worker exit or expired drain deadline can discard both
        # queued and in-flight work. Never count a live request as abandoned.
        unfinished = self._enqueued - self._successful - self._failed - self._skipped_segments
        return SegmentProcessorMetrics(
            queue_capacity=self.queue_size,
            enqueued_segments=self._enqueued,
            dequeued_segments=self._dequeued,
            queue_high_watermark=self._high_watermark,
            queue_final_depth=len(self._pending),
            backlog_failures=self._backlog_failures,
            skipped_segments=self._skipped_segments,
            abandoned_segments=unfinished if self._abandoned else 0,
            median_asr_seconds=asr_median,
            p95_asr_seconds=asr_p95,
            median_translation_seconds=mt_median,
            p95_translation_seconds=mt_p95,
            pretranslations=self._pretranslations,
            pretranslation_hits=self._hits,
            prefills=self._prefills,
            successful_segments=self._successful,
            failed_segments=self._failed,
            average_queue_wait_seconds=queue_average,
            median_queue_wait_seconds=queue_median,
            p95_queue_wait_seconds=queue_p95,
            average_processing_seconds=processing_average,
            median_processing_seconds=processing_median,
            p95_processing_seconds=processing_p95,
            average_rtf=rtf_average,
            median_rtf=rtf_median,
            p95_rtf=rtf_p95,
            average_russian_latency_seconds=russian_average,
            median_russian_latency_seconds=russian_median,
            p95_russian_latency_seconds=russian_p95,
            average_chinese_latency_seconds=chinese_average,
            median_chinese_latency_seconds=chinese_median,
            p95_chinese_latency_seconds=chinese_p95,
            retained_results=len(self._results),
            worker_exited=self._worker_exited.is_set()
            and (self._thread is None or not self._thread.is_alive()),
        )
