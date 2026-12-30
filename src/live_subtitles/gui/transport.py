"""Bounded worker-to-GUI IPC and a transcript-free shutdown summary."""
from __future__ import annotations

import queue
import sys
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable

from ..diagnostic_logging import diagnostic_logger
from ..pipeline.base import PipelinePrepareMetrics
from ..realtime.metrics import LiveVadMetrics
from ..realtime.segment_processor import SegmentProcessorMetrics
from .events import ChineseClause, FatalErrorEvent, GuiEvent, RussianPreview, SessionFinishedEvent, StoppedEvent


@dataclass(frozen=True)
class CompactVadResult:
    metrics: LiveVadMetrics
    stop_reason: str


@dataclass(frozen=True)
class CompactLiveResult:
    vad: CompactVadResult
    subtitle_metrics: SegmentProcessorMetrics
    prepare_metrics: PipelinePrepareMetrics
    errors: tuple[str, ...]

    @property
    def succeeded(self) -> bool:
        return not self.errors


@dataclass(frozen=True)
class LiveWorkerSummary:
    result: CompactLiveResult
    vad_session_creation_count: int
    asr_model_load_count: int
    translation_tokenizer_load_count: int
    translation_model_load_count: int
    vad_load_seconds: float
    asr_load_seconds: float
    translation_load_seconds: float
    translation_device: str
    translation_dtype: str


class ProcessEventTransport:
    """One worker's pipe and single-writer counters, never read by the Tk thread.

    A Queue.get_nowait() can still block while reading a partially written frame.
    The dedicated parent reader below receives frames and exposes only an ordinary
    thread queue to Tk. Each side closes its unused pipe endpoint after spawn, so
    killing the writer also releases a reader waiting for the remainder of a frame.
    """

    def __init__(self, context: Any, capacity: int = 256) -> None:
        self.capacity = capacity
        self.reader, self.writer = context.Pipe(duplex=False)
        # Each counter has a single writer: the worker writes enqueue/overflow/HWM
        # and the GUI writes dequeue.  Raw values avoid an abandoned process-shared
        # lock freezing Tk after a worker exits on Windows.
        self.enqueued = context.RawValue("L", 0)
        self.dequeued = context.RawValue("L", 0)
        self.high_watermark = context.RawValue("L", 0)
        self.overflow_count = context.RawValue("L", 0)
        # Lossy indicators have one writer each. They never compete with
        # reliable subtitle events for pipe capacity, even during a drag.
        self.input_level = context.RawValue("L", 0)
        self.pretranslation_hits = context.RawValue("L", 0)
        self._send_lock = threading.Lock()

    def __getstate__(self) -> dict[str, Any]:
        state = self.__dict__.copy()
        state.pop("_send_lock")
        if sys.platform == "win32":
            from multiprocessing.context import get_spawning_popen

            # The default Windows pipe reducer leaves duplicates in the parent
            # until the child unpickles them. An early crash then prevents EOF
            # forever. Put both duplicates directly in the new process instead.
            child = get_spawning_popen()
            if child is not None:
                state["reader"] = child.duplicate_for_child(self.reader.fileno())
                state["writer"] = child.duplicate_for_child(self.writer.fileno())
        return state

    def __setstate__(self, state: dict[str, Any]) -> None:
        if sys.platform == "win32" and isinstance(state["writer"], int):
            from multiprocessing.connection import PipeConnection

            state["reader"] = PipeConnection(state["reader"], writable=False)
            state["writer"] = PipeConnection(state["writer"], readable=False)
        self.__dict__.update(state)
        # This lock belongs to this process only. A killed worker cannot leave
        # a lock held in Tk, and concurrent worker callbacks cannot interleave
        # Connection.send frames or corrupt the single-writer counters.
        self._send_lock = threading.Lock()

    def put(self, event: GuiEvent) -> bool:
        with self._send_lock:
            depth = self.enqueued.value - self.dequeued.value
            if isinstance(event, (RussianPreview, ChineseClause)) and event.text and depth >= self.capacity // 2:
                return True
            if depth >= self.capacity:
                self.overflow_count.value += 1
                return False
            # Publish the count before the frame: the receiver can consume a
            # small message before send() returns in the worker.
            self.enqueued.value += 1
            depth = self.enqueued.value - self.dequeued.value
            self.high_watermark.value = max(self.high_watermark.value, depth)
            self.writer.send(event)
            return True

    def put_summary(self, summary: LiveWorkerSummary) -> None:
        # There is one reserved parent inbox slot for the final summary.
        with self._send_lock:
            self.writer.send(summary)

    def close(self) -> None:
        self.reader.close()
        self.writer.close()


class ProcessStopSignal:
    """Idempotent stop flag with no cross-process synchronization lock."""

    def __init__(self, context: Any) -> None:
        self._flag = context.RawValue("b", 0)
        self._dump_requested = context.RawValue("b", 0)

    def request_diagnostics(self) -> None:
        self._dump_requested.value = 1

    def set(self) -> None:
        self._flag.value = 1

    def is_set(self) -> bool:
        return bool(self._flag.value)

    def wait(self) -> None:
        # Only the worker's daemon forwarder waits. Tk just writes the byte,
        # including after a worker is terminated inside a native call.
        while not self.is_set():
            if self._dump_requested.value:
                self._dump_requested.value = 0
                from ..fault_diagnostics import dump_threads
                dump_threads()
            time.sleep(0.025)


class ParentProcessEventQueue:
    """GuiEventQueue-compatible parent view over a process transport."""

    def __init__(
        self,
        transport: ProcessEventTransport,
        on_summary: Callable[[LiveWorkerSummary], None],
    ) -> None:
        self.transport = transport
        self.capacity = transport.capacity
        self._on_summary = on_summary
        self._inbox: queue.Queue[GuiEvent | LiveWorkerSummary] = queue.Queue(maxsize=self.capacity + 1)
        self._reader_thread: threading.Thread | None = None
        self._reader_finished = threading.Event()
        self._discarded = threading.Event()
        self._receive_error: str | None = None
        self.terminal_seen = False
        self.fatal_seen = False
        self.stop_reason: str | None = None

    def start_receiver(self) -> None:
        """Call only after spawn has copied both endpoints into the worker."""

        self.transport.writer.close()
        self._reader_thread = threading.Thread(
            target=self._receive,
            name="subtitle-overlay-event-reader",
            daemon=True,
        )
        try:
            self._reader_thread.start()
        except BaseException:
            self.transport.reader.close()
            self._reader_finished.set()
            raise

    def _receive(self) -> None:
        try:
            while not self._discarded.is_set():
                item = self.transport.reader.recv()
                if not isinstance(item, (GuiEvent, LiveWorkerSummary)):
                    self._receive_error = "Worker sent an unknown GUI event."
                    break
                if self._discarded.is_set():
                    break
                try:
                    self._inbox.put_nowait(item)
                except queue.Full:
                    # Stop reading on a protocol violation; never buffer or keep
                    # discarding an unbounded stream from a defective producer.
                    self._receive_error = "GUI event receiver capacity exceeded."
                    break
        except EOFError:
            pass
        except Exception as exc:
            self._receive_error = f"GUI event receiver failed: {type(exc).__name__}."
            diagnostic_logger().exception("Worker event pipe receive failed")
        finally:
            self.transport.reader.close()
            self._reader_finished.set()

    @property
    def reader_finished(self) -> bool:
        return self._reader_finished.is_set()

    @property
    def settled(self) -> bool:
        return self.reader_finished and self._inbox.empty()

    def discard(self) -> None:
        """Release an unused inbox without joining a possibly active receiver."""

        self._discarded.set()
        if self._reader_thread is None:
            self.transport.close()
            self._reader_finished.set()

    @property
    def enqueued(self) -> int:
        return int(self.transport.enqueued.value)

    @property
    def dequeued(self) -> int:
        return int(self.transport.dequeued.value)

    @property
    def high_watermark(self) -> int:
        return int(self.transport.high_watermark.value)

    @property
    def overflow_count(self) -> int:
        return int(self.transport.overflow_count.value)

    @property
    def fatal_message(self) -> str | None:
        if self._receive_error:
            return self._receive_error
        if self.overflow_count:
            return f"GUI event queue overflow ({self.capacity}); the session was stopped."
        return None

    @property
    def size(self) -> int:
        return max(0, self.enqueued - self.dequeued)

    def drain(self, limit: int = 128) -> tuple[GuiEvent, ...]:
        events: list[GuiEvent] = []
        while len(events) < limit:
            try:
                item = self._inbox.get_nowait()
            except queue.Empty:
                break
            if isinstance(item, LiveWorkerSummary):
                self._on_summary(item)
                continue
            events.append(item)
            self.transport.dequeued.value += 1
            if isinstance(item, (StoppedEvent, FatalErrorEvent)):
                self.terminal_seen = True
            if isinstance(item, FatalErrorEvent):
                self.fatal_seen = True
            elif isinstance(item, StoppedEvent):
                self.stop_reason = item.reason
            elif isinstance(item, SessionFinishedEvent):
                self.stop_reason = item.stop_reason
        return tuple(events)
