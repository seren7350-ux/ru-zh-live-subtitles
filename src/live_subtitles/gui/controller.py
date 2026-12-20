"""Background session lifecycle and bounded GUI event transport."""

from __future__ import annotations

import queue
import re
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Protocol

from ..diagnostic_logging import sanitize_diagnostic_text
from ..realtime.metrics import TimingAccumulator
from .events import (
    GuiEvent,
    ListeningEvent,
    ModelsReadyEvent,
    PreparingEvent,
    RussianConfirmed,
    SegmentErrorEvent,
    SessionFinishedEvent,
    SessionMetricsSnapshot,
    StoppedEvent,
    SubtitleEvent,
)


DEMO_LONG_RUSSIAN = (
    "Сначала создайте таблицу и выберите первичный ключ. "
    "Затем добавьте внешний ключ, который ссылается на родительскую таблицу. "
    "Проверьте, что при удалении записи не нарушается ссылочная целостность. " * 7
).strip()
DEMO_LONG_CHINESE = (
    "先创建表并选择主键，再添加指向父表的外键。"
    "最后检查删除记录时是否仍然满足参照完整性约束。" * 7
)

DEFAULT_GUI_QUEUE_SIZE = 256


class GuiControllerError(RuntimeError):
    """Raised when the GUI/session boundary cannot operate safely."""


def sanitize_message(error: object) -> str:
    """Remove likely user and temporary paths from a displayed worker error."""

    message = str(error).replace("\r", " ").replace("\n", " ").strip()
    replacements = {
        str(Path.home()): "<home>",
        str(Path(tempfile.gettempdir())): "<temp>",
    }
    for raw, replacement in replacements.items():
        message = re.sub(re.escape(raw), replacement, message, flags=re.IGNORECASE)
    return sanitize_diagnostic_text(message) if message else "Unknown background error."


class GuiEventQueue:
    """A bounded queue that reports overload instead of silently dropping events."""

    def __init__(self, capacity: int = DEFAULT_GUI_QUEUE_SIZE) -> None:
        if not 8 <= capacity <= 4_096:
            raise ValueError("GUI event queue capacity must be between 8 and 4096.")
        self.capacity = capacity
        self._queue: queue.Queue[GuiEvent] = queue.Queue(maxsize=capacity)
        self._lock = threading.Lock()
        self.enqueued = 0
        self.dequeued = 0
        self.high_watermark = 0
        self.overflow_count = 0
        self.fatal_message: str | None = None

    def put(self, event: GuiEvent) -> bool:
        try:
            self._queue.put_nowait(event)
        except queue.Full:
            with self._lock:
                self.overflow_count += 1
                self.fatal_message = (
                    f"GUI event queue overflow ({self.capacity}); the session was stopped."
                )
            return False
        with self._lock:
            self.enqueued += 1
            self.high_watermark = max(self.high_watermark, self._queue.qsize())
        return True

    def drain(self, limit: int = 128) -> tuple[GuiEvent, ...]:
        events: list[GuiEvent] = []
        for _ in range(limit):
            try:
                events.append(self._queue.get_nowait())
            except queue.Empty:
                break
            else:
                self._queue.task_done()
        with self._lock:
            self.dequeued += len(events)
        return tuple(events)

    @property
    def size(self) -> int:
        return self._queue.qsize()


@dataclass(frozen=True)
class GuiMetricsSnapshot:
    events_enqueued: int
    events_dequeued: int
    event_queue_high_watermark: int
    event_queue_capacity: int
    event_queue_final_depth: int
    event_queue_overflows: int
    displayed_subtitles: int
    failed_segments: int
    average_render_latency_seconds: float
    median_render_latency_seconds: float
    p95_render_latency_seconds: float
    maximum_mainloop_delay_seconds: float
    confirmed_sources: int = 0
    preview_updates: int = 0
    skipped_translations: int = 0
    auto_skipped_displays: int = 0
    manual_skipped_displays: int = 0
    auto_skip_fraction: float = 0.
    auto_interrupted_displays: int = 0
    manual_interrupted_displays: int = 0
    page_turns: int = 0
    alignment_mismatches: int = 0
    received_translations: int = 0
    archived_sources: int = 0
    archived_bilingual: int = 0
    display_queue_high_watermark: int = 0
    pending_displays: int = 0


class QueueStatistics(Protocol):
    @property
    def capacity(self) -> int: ...

    @property
    def enqueued(self) -> int: ...

    @property
    def dequeued(self) -> int: ...

    @property
    def size(self) -> int: ...

    @property
    def high_watermark(self) -> int: ...

    @property
    def overflow_count(self) -> int: ...


class GuiMetrics:
    def __init__(self, event_queue: QueueStatistics) -> None:
        self.event_queue = event_queue
        self.render_latencies = TimingAccumulator()
        self.mainloop_delays = TimingAccumulator()
        self.confirmed_sources = 0
        self.preview_updates = 0
        self.skipped_translations = 0
        self.displayed_subtitles = 0
        self.failed_segments = 0
        self.auto_skipped_displays = self.manual_skipped_displays = 0
        self.auto_interrupted_displays = self.manual_interrupted_displays = 0
        self.page_turns = self.alignment_mismatches = 0
        self.received_translations = self.archived_sources = self.archived_bilingual = 0
        self.display_queue_high_watermark = self.pending_displays = 0

    def snapshot(self) -> GuiMetricsSnapshot:
        _, average, median, p95, _ = self.render_latencies.summary()
        _, _, _, _, maximum_delay = self.mainloop_delays.summary()
        decided = self.displayed_subtitles + self.auto_skipped_displays + self.manual_skipped_displays
        return GuiMetricsSnapshot(
            events_enqueued=self.event_queue.enqueued,
            events_dequeued=self.event_queue.dequeued,
            event_queue_high_watermark=self.event_queue.high_watermark,
            event_queue_capacity=self.event_queue.capacity,
            event_queue_final_depth=self.event_queue.size,
            event_queue_overflows=self.event_queue.overflow_count,
            displayed_subtitles=self.displayed_subtitles,
            confirmed_sources=self.confirmed_sources,
            preview_updates=self.preview_updates,
            skipped_translations=self.skipped_translations,
            auto_skipped_displays=self.auto_skipped_displays,
            manual_skipped_displays=self.manual_skipped_displays,
            auto_skip_fraction=self.auto_skipped_displays / max(1, decided),
            auto_interrupted_displays=self.auto_interrupted_displays,
            manual_interrupted_displays=self.manual_interrupted_displays,
            page_turns=self.page_turns,
            alignment_mismatches=self.alignment_mismatches,
            received_translations=self.received_translations,
            archived_sources=self.archived_sources,
            archived_bilingual=self.archived_bilingual,
            display_queue_high_watermark=self.display_queue_high_watermark,
            pending_displays=self.pending_displays,
            failed_segments=self.failed_segments,
            average_render_latency_seconds=average,
            median_render_latency_seconds=median,
            p95_render_latency_seconds=p95,
            maximum_mainloop_delay_seconds=maximum_delay,
        )


class DemoOverlayController:
    """Offline visual demo with no microphone, network, or model access."""

    def __init__(
        self,
        *,
        duration: float = 30.0,
        event_queue: GuiEventQueue | None = None,
        clock: Callable[[], float] = time.perf_counter,
        sleeper: Callable[[float], None] = time.sleep,
    ) -> None:
        if duration < 0 or duration > 3_600:
            raise ValueError("Demo duration must be 0 (until stopped) or at most 3600 seconds.")
        self.duration = duration
        self.events = event_queue or GuiEventQueue()
        self.metrics = GuiMetrics(self.events)
        self._clock = clock
        self._sleeper = sleeper
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def _emit(self, event: GuiEvent) -> bool:
        accepted = self.events.put(event)
        if not accepted:
            self._stop_event.set()
        return accepted

    def _run(self) -> None:
        started = self._clock()
        self._emit(PreparingEvent("Demo: preparing without models", self._clock()))
        self._sleeper(0.25)
        self._emit(ModelsReadyEvent(0.0, 0.0, 0.0, 0.0, "demo", self._clock()))
        self._emit(ListeningEvent("demo input (microphone is not opened)", self._clock()))
        samples = (
            ("Здравствуйте! Лекция начинается.", "您好！讲座现在开始。", 2.),
            ("Что такое первичный ключ?", "什么是主键？", 2.),
            ("Он однозначно определяет строку.", "主键能唯一标识一行。", 2.),
            (DEMO_LONG_RUSSIAN, DEMO_LONG_CHINESE, 2.),
        )
        index = 0
        error_emitted = False
        start = 0.
        next_emit = started
        while not self._stop_event.is_set() and (
            self.duration == 0 or self._clock() - started < self.duration
        ):
            now = self._clock()
            russian, chinese, interval = samples[index % len(samples)]
            if now >= next_emit:
                index += 1
                duration = interval - .5
                if not self._emit(RussianConfirmed(index, russian, start, start + duration, now)):
                    break
                if not self._emit(
                    SubtitleEvent(
                        index, russian, chinese, duration, 0.3, 0.7, now,
                        start_seconds=start, end_seconds=start + duration,
                    )
                ):
                    break
                start += interval
                next_emit = now + interval
                if index >= 2 and not error_emitted:
                    error_emitted = True
                    self._emit(
                        SegmentErrorEvent(
                            index=index + 1,
                            stage="translation",
                            message="demo segment error",
                            created_at=self._clock(),
                        )
                    )
            self._sleeper(0.02)
        reason = "user requested stop" if self._stop_event.is_set() else "demo duration elapsed"
        metrics = SessionMetricsSnapshot(
            captured_blocks=0,
            processed_blocks=0,
            detected_segments=index,
            successful_subtitles=index,
            failed_subtitles=int(error_emitted),
            dropped_blocks=0,
            sequence_gaps=0,
            audio_queue_high_watermark=0,
            audio_queue_capacity=0,
            segment_queue_high_watermark=0,
            segment_queue_capacity=0,
            microphone_closed=True,
            vad_worker_exited=True,
            subtitle_worker_exited=True,
        )
        self._emit(
            SessionFinishedEvent(
                succeeded=True,
                stop_reason=reason,
                successful_subtitles=index,
                failed_subtitles=int(error_emitted),
                metrics=metrics,
                created_at=self._clock(),
            )
        )
        self._emit(StoppedEvent(reason, self._clock()))

    def start(self) -> bool:
        if self.running:
            return False
        self.events.fatal_message = None
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._run, name="subtitle-overlay-demo", daemon=True
        )
        self._thread.start()
        return True

    def request_stop(self, _reason: str = "user requested stop") -> None:
        self._stop_event.set()
    def close(self) -> None:
        self._stop_event.set()
