"""Process-isolated live pipeline controller for a responsive message loop."""

from __future__ import annotations

import math
import multiprocessing
import os
import threading
import time
import uuid
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Callable

from ..audio.recording import AudioDevice, AudioDeviceError, select_input_device
from ..audio.replay import ReplayInput
from ..diagnostic_logging import (
    configure_diagnostic_logging,
    diagnostic_logger,
    sanitize_diagnostic_text,
)
from ..realtime.live_subtitles import LiveTerminalSession
from ..realtime.vad_model import SAMPLE_RATE
from ..realtime.confirmed_speech import ConfirmedSpeech
from ..pipeline.unified import UnifiedPipeline
from ..realtime.segment_processor import LiveSubtitleResult
from ..windows_job import ChildProcessJob
from .transport import (CompactLiveResult, CompactVadResult, LiveWorkerSummary, ParentProcessEventQueue,
                        ProcessEventTransport, ProcessStopSignal)
from .controller import GuiMetrics, sanitize_message
from .events import (
    FatalErrorEvent,
    GuiEvent,
    ListeningEvent,
    ModelsReadyEvent,
    PreparingEvent,
    ChineseClause,
    RussianConfirmed,
    RussianPreview,
    SegmentErrorEvent,
    SessionFinishedEvent,
    SessionMetricsSnapshot,
    StoppedEvent,
    SubtitleEvent,
    TranslationRuntimeEvent,
)


@dataclass(frozen=True)
class LiveWorkerConfig:
    device_index: int | None
    duration: float
    audio_queue_size: int
    segment_queue_size: int
    vad_threshold: float
    negative_threshold: float
    min_silence_ms: int
    speech_pad_ms: int
    pre_roll_ms: int
    min_segment_ms: int
    max_segment_seconds: float
    session_id: str | None = None
    log_filename: str | None = None
    glossary: Path | None = None
    selected_device: AudioDevice | None = None
    translation_mode: str = "auto"
    smart_segments: bool = True
    pretranslate: bool = True
    replay: Path | None = None


def _session_metrics(result: Any) -> SessionMetricsSnapshot:
    vad = result.vad.metrics
    subtitles = result.subtitle_metrics
    return SessionMetricsSnapshot(
        captured_blocks=vad.captured_blocks,
        processed_blocks=vad.processed_blocks,
        detected_segments=vad.detected_segments,
        successful_subtitles=subtitles.successful_segments,
        failed_subtitles=subtitles.failed_segments,
        dropped_blocks=vad.dropped_blocks,
        sequence_gaps=vad.sequence_gaps,
        audio_queue_high_watermark=vad.queue_high_watermark,
        audio_queue_capacity=vad.queue_capacity,
        segment_queue_high_watermark=subtitles.queue_high_watermark,
        segment_queue_capacity=subtitles.queue_capacity,
        microphone_closed=vad.microphone_closed,
        vad_worker_exited=vad.worker_exited,
        subtitle_worker_exited=subtitles.worker_exited,
    )


def _build_session(
    config: LiveWorkerConfig,
    on_result: Callable[[LiveSubtitleResult], None],
    on_listening: Callable[[], None],
    emit: Callable[[GuiEvent], None],
) -> LiveTerminalSession:
    # The spawned worker has a different PortAudio table from the GUI.
    replay = ReplayInput(config.replay) if config.replay else None
    device_index = None if replay else config.device_index
    if not replay and config.selected_device is not None:
        current = select_input_device(device_index)
        if not current.same_endpoint_name(config.selected_device):
            raise AudioDeviceError("Selected microphone is no longer available. Refresh and choose another device.")

    def confirmed(index: int, segment: ConfirmedSpeech) -> None:
        emit(RussianConfirmed(index, segment.russian_text, segment.start_sample / SAMPLE_RATE,
                              segment.end_sample / SAMPLE_RATE, time.perf_counter(), segment.next_preview))

    session = LiveTerminalSession(
        device_index=device_index,
        sounddevice_module=replay,
        sleeper=replay.pump if replay else time.sleep,
        duration=config.duration,
        audio_queue_size=config.audio_queue_size,
        segment_queue_size=config.segment_queue_size,
        skip_on_segment_backlog=True,
        threshold=config.vad_threshold,
        negative_threshold=config.negative_threshold,
        min_silence_ms=config.min_silence_ms,
        speech_pad_ms=config.speech_pad_ms,
        pre_roll_ms=config.pre_roll_ms,
        min_segment_ms=config.min_segment_ms,
        max_segment_seconds=config.max_segment_seconds,
        on_result=on_result,
        on_clause=lambda index, text, now: emit(ChineseClause(index, text, now)),
        on_listening=on_listening,
        on_confirmed=confirmed,
        on_preview=lambda text: emit(RussianPreview(text, time.perf_counter())),
        pretranslate=config.pretranslate,
        smart_segments=config.smart_segments,
        on_skipped=lambda index: emit(SegmentErrorEvent(index, "backlog", "Translation queue is full.", time.perf_counter())),
        retain_results=False,
        pipeline=UnifiedPipeline(
            glossary=config.glossary,
            translation_mode=config.translation_mode,
            cpu_prompt_cache=config.smart_segments and config.pretranslate,
            on_runtime=lambda runtime: emit(TranslationRuntimeEvent(runtime, time.perf_counter())),
        ),
    )
    if replay:
        replay.request_stop = session.request_stop
    return session


class PreparationCancelled(Exception):
    """A normal cancellation at a model preparation boundary."""


def _live_process_main(
    config: LiveWorkerConfig,
    transport: ProcessEventTransport,
    stop_signal: Any,
    session_builder: Callable[..., LiveTerminalSession] = _build_session,
) -> None:
    """Own model lifetimes and publish capture events outside the GUI process."""

    transport.reader.close()
    logger = configure_diagnostic_logging(
        filename=config.log_filename or f"worker-{os.getppid()}.log",
        session_id=config.session_id,
    )
    logger.info("Worker started; pid=%s; parent_pid=%s", os.getpid(), os.getppid())
    from ..fault_diagnostics import enable_fault_diagnostics, close_fault_diagnostics
    enable_fault_diagnostics("worker")
    stop_thread: threading.Thread | None = None
    session_complete = threading.Event()
    session = None

    def emit(event: GuiEvent) -> None:
        if not session_complete.is_set() and not transport.put(event):
            stop_signal.set()

    try:
        emit(PreparingEvent("Preparing cached models...", time.perf_counter()))
        session_holder: dict[str, LiveTerminalSession] = {}

        def on_result(result: LiveSubtitleResult) -> None:
            created = time.perf_counter()
            active = session_holder.get("session")
            if isinstance(active, LiveTerminalSession):
                transport.pretranslation_hits.value = active.processor.pretranslation_hits
            if result.succeeded:
                emit(
                    SubtitleEvent(
                        index=result.index,
                        russian_text=result.russian_text,
                        chinese_text=result.chinese_text,
                        audio_duration_seconds=result.audio_duration_seconds,
                        russian_latency_seconds=result.russian_latency_seconds,
                        chinese_latency_seconds=result.chinese_latency_seconds,
                        created_at=created,
                        start_seconds=getattr(result, "start_seconds", None),
                        end_seconds=getattr(result, "end_seconds", None),
                    )
                )
            else:
                logger.error(
                    "Segment processing failed; index=%s; stage=%s; detail=%s",
                    result.index,
                    result.error_stage or "unknown",
                    result.error or "Segment processing failed.",
                    extra={"sensitive_text": (result.russian_text, result.chinese_text)},
                )
                emit(
                    SegmentErrorEvent(
                        index=result.index,
                        stage=result.error_stage or "unknown",
                        message=sanitize_diagnostic_text(
                            result.error or "Segment processing failed.",
                            sensitive_text=(result.russian_text, result.chinese_text),
                        ),
                        created_at=created,
                    )
                )

        def on_listening() -> None:
            session = session_holder["session"]
            device = session.vad_session.device
            emit(
                ListeningEvent(
                    device_name=str(getattr(device, "name", "default input device")),
                    created_at=time.perf_counter(),
                )
            )

        session = session_builder(config, on_result, on_listening, emit)
        session_holder["session"] = session
        if isinstance(session, LiveTerminalSession):
            def publish_level(rms: float) -> None:
                fraction = math.log10(rms) * .43 + 1.4 if rms > 0 else 0.
                transport.input_level.value = round(18 * min(1., max(0., fraction)))
            session.vad_session.on_level = publish_level

        def preparation_progress(stage: str) -> None:
            if stop_signal.is_set():
                raise PreparationCancelled()
            logger.info("Preparing stage: %s", stage)
            emit(PreparingEvent(f"Preparing {stage}", time.perf_counter()))
        session.preparation_progress = preparation_progress

        def forward_stop() -> None:
            stop_signal.wait()
            if session_complete.is_set():
                return
            logger.info("Worker stop signal received")
            try:
                session.request_stop("GUI requested stop")
            except Exception:
                logger.exception("Worker stop forwarding failed")
            while not session_complete.wait(0.1):
                if getattr(stop_signal, "_dump_requested", None) is not None and stop_signal._dump_requested.value:
                    stop_signal._dump_requested.value = 0
                    from ..fault_diagnostics import dump_threads
                    dump_threads()

        stop_thread = threading.Thread(
            target=forward_stop, name="overlay-stop-forwarder", daemon=True
        )
        stop_thread.start()
        logger.info("Model preparation started")
        prepared = session.prepare()
        if stop_signal.is_set():
            raise PreparationCancelled()
        logger.info("Model preparation finished")
        translator = session.pipeline.translator
        assert translator is not None
        emit(
            ModelsReadyEvent(
                vad_prepare_seconds=float(session.vad_session.vad.load_seconds),
                asr_prepare_seconds=float(prepared.asr_prepare_seconds),
                translation_prepare_seconds=float(prepared.translation_prepare_seconds),
                total_prepare_seconds=float(prepared.total_prepare_seconds),
                translation_device=str(
                    getattr(translator, "actual_device", None)
                    or getattr(translator, "requested_device", "unknown")
                ),
                created_at=time.perf_counter(),
            )
        )
        if stop_signal.is_set():
            session.request_stop("GUI requested stop")
        result = session.run()
        logger.info(
            "Session finished; succeeded=%s; stop_reason=%s; errors=%s",
            result.succeeded, result.vad.stop_reason, len(result.errors),
        )
        compact = CompactLiveResult(
            vad=CompactVadResult(result.vad.metrics, str(result.vad.stop_reason)),
            subtitle_metrics=result.subtitle_metrics,
            prepare_metrics=result.prepare_metrics,
            errors=tuple(result.errors),
        )
        emit(
            SessionFinishedEvent(
                succeeded=bool(result.succeeded),
                stop_reason=str(result.vad.stop_reason),
                successful_subtitles=int(result.subtitle_metrics.successful_segments),
                failed_subtitles=int(result.subtitle_metrics.failed_segments),
                metrics=_session_metrics(result),
                created_at=time.perf_counter(),
            )
        )
        if result.errors:
            emit(FatalErrorEvent(sanitize_message("; ".join(result.errors)), time.perf_counter()))
        else:
            emit(StoppedEvent(str(result.vad.stop_reason), time.perf_counter()))
        transport.put_summary(
            LiveWorkerSummary(
                result=compact,
                vad_session_creation_count=int(session.vad_session.vad.session_creation_count),
                asr_model_load_count=int(session.pipeline.recognizer.model_load_count),
                translation_tokenizer_load_count=int(translator.tokenizer_load_count),
                translation_model_load_count=int(translator.model_load_count),
                vad_load_seconds=float(session.vad_session.vad.load_seconds),
                asr_load_seconds=float(session.pipeline.recognizer.model_load_seconds),
                translation_load_seconds=float(translator.total_load_seconds),
                translation_device=str(getattr(translator, "actual_device", "unknown")),
                translation_dtype=str(getattr(translator, "dtype", "unknown")),
            )
        )
    except PreparationCancelled:
        logger.info("Model preparation cancelled")
        emit(StoppedEvent("Preparation cancelled", time.perf_counter()))
    except Exception as exc:
        logger.exception("Worker session failed")
        try:
            emit(
                FatalErrorEvent(
                    f"{type(exc).__name__}: {sanitize_message(exc)}",
                    time.perf_counter(),
                )
            )
        except (OSError, EOFError):
            logger.exception("Unable to report worker failure to parent")
    finally:
        # Wake the forwarder on a natural finish without reporting a GUI stop.
        session_complete.set()
        stop_signal.set()
        if stop_thread is not None:
            stop_thread.join(timeout=0.2)
        if session is not None:
            close = getattr(session.pipeline, "close", None)
            if close is not None:
                close()
        transport.writer.close()
        logger.info("Worker exiting")
        close_fault_diagnostics()


class LiveProcessOverlayController:
    """Start one isolated live-session process and expose GUI controller semantics."""

    def __init__(
        self,
        config: LiveWorkerConfig,
        *,
        context: Any | None = None,
        process_target: Callable[..., None] = _live_process_main,
    ) -> None:
        self.config = config
        self.context = context or multiprocessing.get_context("spawn")
        self.process_target = process_target
        self.transport = ProcessEventTransport(self.context)
        self.last_summary: LiveWorkerSummary | None = None
        self.last_result: CompactLiveResult | None = None
        self.events = ParentProcessEventQueue(self.transport, self._accept_summary)
        self.metrics = GuiMetrics(self.events)
        self._process: Any | None = None
        self._job: ChildProcessJob | None = None
        self._stop_signal: Any | None = None
        self._logger = diagnostic_logger()
        self._started = False
        self._exit_reported = False
        self._stop_reason: str | None = None
        self._termination_requested = False
        self._kill_requested = False
        self._receiver_failure_reported = False
        self.last_exitcode: int | None = None

    def _accept_summary(self, summary: LiveWorkerSummary) -> None:
        self.last_summary = summary
        self.last_result = summary.result

    @property
    def running(self) -> bool:
        return self._process is not None and bool(self._process.is_alive())

    @property
    def shutdown_complete(self) -> bool:
        """The worker is gone and all final events/exit diagnostics were consumed."""

        return not self.running and (self._process is None or self._exit_reported)

    def set_device_index(self, device_index: int | None, selected_device: AudioDevice | None = None) -> bool:
        """Set the next worker's microphone while fully stopped."""

        if not self.shutdown_complete:
            return False
        self.config = replace(self.config, device_index=device_index, selected_device=selected_device)
        return True

    def set_translation_mode(self, mode: str) -> None:
        if self.shutdown_complete:
            self.config = replace(self.config, translation_mode=mode)

    def set_caption_engine(self, *, smart_segments: bool, pretranslate: bool) -> None:
        if self.shutdown_complete:
            self.config = replace(self.config, smart_segments=smart_segments, pretranslate=pretranslate)

    def start(self) -> bool:
        if self.running:
            return False
        if self._process is not None and not self._exit_reported:
            # Keep the old session's final subtitles/summary available to poll.
            return False
        self.dispose()
        self.transport = ProcessEventTransport(self.context)
        self.events = ParentProcessEventQueue(self.transport, self._accept_summary)
        self.metrics.event_queue = self.events
        self.last_summary = None
        self.last_result = None
        self.last_exitcode = None
        self._exit_reported = False
        self._stop_reason = None
        self._termination_requested = False
        self._kill_requested = False
        self._receiver_failure_reported = False
        self.config = replace(
            self.config,
            session_id=uuid.uuid4().hex,
            log_filename=f"worker-{os.getpid()}.log",
        )
        self._stop_signal = ProcessStopSignal(self.context)
        self._process = self.context.Process(
            target=self.process_target,
            args=(self.config, self.transport, self._stop_signal),
            name="subtitle-overlay-live-process",
        )
        try:
            self._process.start()
            self._started = True
            self.events.start_receiver()
            # On Windows the multiprocessing sentinel is the native process
            # handle. Silence may produce no pipe traffic to detect a dead GUI.
            if os.name == "nt" and hasattr(self._process, "sentinel"):
                try:
                    self._job = ChildProcessJob(self._process.sentinel)
                except OSError as exc:
                    # A fast startup exit can race AssignProcessToJobObject.
                    # Let poll_process report the child's events and real exit code.
                    if self.running:
                        self._logger.warning(
                            "Worker will use explicit process cleanup (job unavailable: %s).",
                            type(exc).__name__)
        except BaseException:
            self._logger.exception("Worker process startup failed; session=%s", self.config.session_id)
            if self._process.is_alive():
                try:
                    self._process.terminate()
                except OSError:
                    self._logger.exception("Could not terminate worker after startup failure")
            self._close_job()
            self.events.discard()
            self.transport.writer.close()
            if not self._process.is_alive():
                self._process.close()
                self._process = None
                self._exit_reported = True
            raise
        self._logger.info("Worker process started; pid=%s; session=%s", self._process.pid, self.config.session_id)
        return True

    def request_stop(self, reason: str = "user requested stop") -> None:
        if self._stop_signal is not None and self._process is not None and self.running:
            if self._stop_reason is None:
                self._stop_reason = reason
                self._logger.info(
                    "Worker stop requested; pid=%s; session=%s; reason=%s",
                    self._process.pid, self.config.session_id, reason,
                )
            self._stop_signal.set()

    def request_diagnostics(self) -> None:
        if self._stop_signal is not None and self._process is not None and self.running:
            self._logger.info("Requesting worker thread dump; session=%s", self.config.session_id)
            self._stop_signal.request_diagnostics()

    def poll_process(self) -> tuple[GuiEvent, ...]:
        """Report worker death once, after the receiver has delivered its tail.

        No pipe reads, blocking joins, or synchronization locks run on this path.
        The GUI should drain events before calling this on each timer tick.
        """

        if self._process is None or self._exit_reported:
            return ()
        pending = list(self.events.drain(self.events.capacity + 1))
        if self.running:
            if self.events.fatal_message and not self._receiver_failure_reported and not self.events.fatal_seen:
                self._receiver_failure_reported = True
                self.request_stop("GUI event transport failure")
                pending.append(FatalErrorEvent(self.events.fatal_message, time.perf_counter()))
            return tuple(pending)
        if not self.events.settled:
            return tuple(pending)
        self.last_exitcode = self._process.exitcode
        self._process.join(timeout=0)
        self._close_job()
        self._exit_reported = True
        self._logger.info(
            "Worker process exited; pid=%s; session=%s; exitcode=%s; stop_reason=%s; forced=%s",
            self._process.pid, self.config.session_id, self.last_exitcode,
            self._stop_reason or self.events.stop_reason or "none",
            self._termination_requested or self._kill_requested,
        )
        if self.events.fatal_seen:
            return tuple(pending)
        if self.events.fatal_message:
            if not self._receiver_failure_reported:
                pending.append(FatalErrorEvent(self.events.fatal_message, time.perf_counter()))
        elif self.last_exitcode != 0 or not self.events.terminal_seen:
            reason = self._stop_reason or "no completion event received"
            message = f"Subtitle worker exited unexpectedly (exitcode={self.last_exitcode}; {reason})."
            self._logger.error(message)
            pending.append(FatalErrorEvent(message, time.perf_counter()))
        return tuple(pending)

    def terminate(self) -> None:
        if self._process is not None and self.running and not self._termination_requested:
            self._logger.warning("Terminating unresponsive worker; pid=%s; session=%s", self._process.pid, self.config.session_id)
            self._process.terminate()
            self._termination_requested = True

    def kill(self) -> None:
        if self._process is not None and self.running and not self._kill_requested:
            self._logger.error("Killing unresponsive worker; pid=%s; session=%s", self._process.pid, self.config.session_id)
            self._process.kill()
            self._kill_requested = True

    def _close_job(self) -> None:
        if self._job is not None:
            self._job.close()
            self._job = None

    def dispose(self) -> None:
        """Release a stopped process; never wait for a live worker or reader."""

        if self.running:
            return
        if self._process is not None:
            if self._started:
                self._process.join(timeout=0)
            self._process.close()
            self._process = None
        self._close_job()
        self.events.discard()
        self._stop_signal = None
        self._started = False

    def close(self) -> None:
        self.request_stop("window closed")
