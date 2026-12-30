"""CLI wiring and main-thread event consumption for both Python renderers."""

from __future__ import annotations

import argparse
import os
import threading
import time
from dataclasses import asdict, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable
from uuid import UUID, uuid4

from ..audio.recording import AudioDeviceError
from ..caption_options import CaptionOptions
from ..diagnostic_logging import diagnostic_logger, sanitize_diagnostic_text
from ..diagnostic_export import start_export
from ..installed_assets import InstalledAssets, InstalledAssetsReport, display_path
from ..runtime_paths import bundled_resource_path, is_frozen, subtitle_directory
from ..subtitles import CaptionArchive
from ..preferences import Preferences, BOOL_FIELDS, COLOR_FIELDS, NUM_FIELDS
from .controller import DemoOverlayController, GuiMetricsSnapshot, sanitize_message
from .events import (
    FatalErrorEvent,
    ListeningEvent,
    ModelsReadyEvent,
    PreparingEvent,
    GuiEvent,
    ChineseClause,
    RussianConfirmed,
    RussianPreview,
    SegmentErrorEvent,
    SessionFinishedEvent,
    StoppedEvent,
    SubtitleEvent,
    TranslationRuntimeEvent,
)
from .microphone_selector import MICROPHONE_FAILURE, MicrophoneSelectorModel, MicrophoneSelectorSnapshot
from .i18n import preferred_language
from .overlay import ModelPanelCallbacks, MicrophonePanelCallbacks, SubtitleOverlay
from .process_controller import (
    LiveProcessOverlayController,
    LiveWorkerConfig,
    LiveWorkerSummary,
)
from .reading import MIN_HOLD, reading_units
from .session_progress import SessionProgress
from .shutdown import ShutdownProgress
from .state import DEFAULT_OUTLINE_COLOR, SRT_SKIPPED, SubtitleViewState
from .session_view import apply_session_event

if TYPE_CHECKING:
    from .single_instance import InstanceLease


def _bounded(convert: type[int] | type[float], minimum: float, maximum: float, label: str) -> Callable[[str], float]:
    def parse(value: str) -> float:
        try:
            number = convert(value)
        except ValueError as exc:
            expected = "an integer" if convert is int else "a number"
            raise argparse.ArgumentTypeError(f"{label} must be {expected}.") from exc
        if not minimum <= number <= maximum:
            raise argparse.ArgumentTypeError(
                f"{label} must be between {minimum:g} and {maximum:g}."
            )
        return number

    return parse


def _add_gui_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--language", choices=("zh", "en", "ru"))
    parser.add_argument(
        "--background-opacity", "--opacity", dest="opacity",
        type=_bounded(float, 0, 1, "Background opacity"), default=0.88,
    )
    parser.add_argument(
        "--text-opacity", type=_bounded(float, 0, 1, "Text opacity"), default=1.0,
    )
    parser.add_argument("--text-outline", action=argparse.BooleanOptionalAction, default=False)
    parser.add_argument(
        "--srt-dir", type=Path,
        help="folder for automatically saved bilingual SRT sessions (default: ~/ru-zh-live-subtitles/subtitles)",
    )
    parser.add_argument("--show-russian", action=argparse.BooleanOptionalAction, default=False)
    for option in ("--borderless", "--topmost"):
        parser.add_argument(option, action=argparse.BooleanOptionalAction, default=True)
    parser.add_argument("--chinese-font-size", type=_bounded(int, 16, 72, "Chinese font size"), default=34)
    parser.add_argument("--russian-font-size", type=_bounded(int, 10, 48, "Russian font size"), default=20)
    parser.add_argument("--ui-poll-ms", type=_bounded(int, 20, 250, "UI poll interval"), default=20)


def add_gui_subcommands(subparsers: Any) -> None:
    demo = subparsers.add_parser(
        "overlay-demo",
        allow_abbrev=False,
        help="show a model-free, microphone-free bilingual overlay demo",
    )
    demo.add_argument(
        "--duration", type=_bounded(float, 0, 3_600, "Duration"), default=30.0
    )
    _add_gui_arguments(demo)
    demo.add_argument("--auto-start", action=argparse.BooleanOptionalAction, default=True)
    demo.set_defaults(handler=_overlay_demo)

    live = subparsers.add_parser(
        "live-overlay",
        allow_abbrev=False,
        help="show desktop controls and an independent always-on-top caption window",
        description="Offline Russian speech recognition and Chinese subtitles.",
    )
    live.add_argument("--device", type=int, help="input device number")
    live.add_argument("--replay", type=Path, help="play a mono 16 kHz WAV through the live pipeline")
    live.add_argument("--translation-device", choices=("auto", "cpu", "shared"))
    live.add_argument(
        "--duration", type=_bounded(float, 0, 3_600, "Duration"), default=0.0
    )
    live.add_argument("--glossary", type=Path, help="Local Russian-to-Chinese JSON phrase glossary")
    live.add_argument(
        "--segment-queue-size",
        type=_bounded(int, 1, 32, "Segment queue size"),
        default=8,
    )
    live.add_argument(
        "--audio-queue-size", type=_bounded(int, 16, 2_000, "Audio queue size"), default=320
    )
    live.add_argument("--vad-threshold", type=_bounded(float, 0, 1, "VAD threshold"), default=0.5)
    live.add_argument(
        "--negative-threshold",
        type=_bounded(float, 0, 1, "Negative VAD threshold"),
        default=0.35,
    )
    live.add_argument("--min-silence-ms", type=int, default=600)
    live.add_argument("--speech-pad-ms", type=int, default=100)
    live.add_argument("--pre-roll-ms", type=int, default=250)
    live.add_argument("--min-segment-ms", type=int, default=300)
    live.add_argument("--max-segment-seconds", type=float, default=15.0)
    _add_gui_arguments(live)
    live.add_argument(
        "--auto-start", action=argparse.BooleanOptionalAction, default=True
    )
    live.set_defaults(handler=_live_overlay)


class GuiRuntime:
    """Consume immutable events and render only on the message-loop thread."""

    def __init__(
        self,
        root: Any,
        state: SubtitleViewState,
        controller: Any,
        *,
        ui_poll_ms: int,
        microphone_selector: MicrophoneSelectorModel | None = None,
        model_assets: InstalledAssets | None = None,
        instance_lease: InstanceLease | None = None,
        srt_directory: Path | None = None,
        clock: Callable[[], float] = time.perf_counter,
        preferences: Preferences | None = None,
        saved_preferences: dict[str, Any] | None = None,
        desktop: bool = False,
    ) -> None:
        self.root = root
        self.desktop = desktop
        self.state = state
        self.controller = controller
        self.microphone_selector = microphone_selector
        self.model_assets = model_assets
        self.instance_lease = instance_lease
        self.srt_directory = (
            srt_directory.expanduser() if srt_directory is not None
            else subtitle_directory()
        )
        self.archive: CaptionArchive | None = None
        self.ui_poll_ms = ui_poll_ms
        self.clock = clock
        self.exit_code = 0
        self.closing = False
        self.shutdown = ShutdownProgress()
        self._destroyed = False
        self._fatal_message = ""
        self._last_heartbeat = self.clock()
        self._queue_fatal_seen = False
        self._logger = diagnostic_logger()
        self.preferences = preferences
        self._preference_snapshot = dict(saved_preferences or {})
        self._preference_check_at = self.clock()
        self.progress = SessionProgress(self.clock())
        self.root.report_callback_exception = self._handle_callback_exception
        self.overlay: Any
        if desktop:
            from .desktop import DesktopOverlay

            self.overlay = DesktopOverlay(self)
        else:
            self._create_tk_overlay(saved_preferences)
        if model_assets is not None:
            self.refresh_model_assets()

    def _create_tk_overlay(self, saved_preferences: dict[str, Any] | None) -> None:
        root, state = self.root, self.state
        microphone_selector, model_assets = self.microphone_selector, self.model_assets
        microphone_callbacks = None
        if microphone_selector is not None:
            microphone_callbacks = MicrophonePanelCallbacks(
                refresh=self.refresh_microphones,
                select=self.select_microphone,
                snapshot=microphone_selector.snapshot,
                can_change=self.can_change_microphone,
            )
        model_callbacks = None
        if model_assets is not None:
            model_callbacks = ModelPanelCallbacks(
                recheck=self.recheck_model_assets,
                snapshot=model_assets.snapshot,
                open_folder=self.open_model_folder,
                open_instructions=self.open_model_instructions,
            )
        self.overlay = SubtitleOverlay(
            root,
            state,
            on_start=self.start,
            on_stop=self.stop,
            on_clear=self.clear,
            on_exit=self.close,
            on_open_subtitles=self.open_subtitles_folder,
            microphone=microphone_callbacks,
            models=model_callbacks,
        )
        self.overlay.on_restore_defaults = self.restore_defaults
        self.overlay.on_export_logs = self.export_logs
        if saved_preferences and "window_rect" in saved_preferences:
            rect = tuple(saved_preferences["window_rect"])
            if rect[3] == 280 and "auto_start" not in saved_preferences:
                # The previous version saved its fixed default height on startup.
                rect = (*rect[:3], 0)
            self.overlay.restore_geometry(rect)

    def _handle_callback_exception(
        self,
        exception_type: type[BaseException],
        exception: BaseException,
        traceback_object: Any,
    ) -> None:
        """Persist the traceback even when the executable has no console."""

        self._logger.error(
            "GUI callback failed; type=%s", exception_type.__name__,
            exc_info=(exception_type, exception, traceback_object),
            extra={"sensitive_text": self._caption_texts()},
        )
        self.exit_code = 2
        detail = sanitize_diagnostic_text(exception, sensitive_text=self._caption_texts())
        self._fatal_message = self._fatal_message or f"GUI error: {type(exception).__name__}: {detail}"
        self.state.set_status("Fatal error")
        self.state.latest_error = self._fatal_message
        try:
            self.overlay.set_running(self._session_active(), closing=self.closing)
            self.overlay.render()
        except Exception:
            self._logger.exception(
                "GUI error display failed", extra={"sensitive_text": self._caption_texts()}
            )
        try:
            if self.controller.running:
                self.shutdown.begin(self.clock())
            self.controller.request_stop("GUI callback error")
        except Exception:
            self._logger.exception("Unable to request stop after GUI callback failure")

    def _caption_texts(self) -> tuple[str, ...]:
        state = self.state
        texts = {state.preview, state._source, state.russian_line, state.chinese_line}
        # While a clause is visible, the previous final and the sources
        # waiting behind it can also occur in a rendering exception.
        texts.update(state._waiting_sources.values())
        if state.reading.current:
            texts.update((state.reading.current.russian_text, state.reading.current.chinese_text))
        view = getattr(getattr(self, "overlay", None), "subtitle_view", None)
        if view and getattr(view, "page_lines", ()):
            texts.update(view.page_lines)
            texts.add(view.page_text)
        for entry in state.reading.pending:
            texts.update((entry.russian_text, entry.chinese_text))
        texts.discard("")
        return tuple(texts)

    def _session_active(self) -> bool:
        """A dead process still owns the session until the receiver drains its tail."""
        complete = getattr(self.controller, "shutdown_complete", None)
        return bool(self.controller.running) if complete is None else not complete

    def save_preferences(self) -> None:
        if self.preferences is None or self._destroyed:
            return
        values = {key: getattr(self.state, key) for key in (*BOOL_FIELDS, *NUM_FIELDS, *COLOR_FIELDS)}
        values["ui_language"] = self.state.ui_language
        values["translation_mode"] = self.state.translation_mode
        values["captions"] = asdict(self.state.captions)
        if self.desktop:
            for retired in ("topmost", "borderless", "toolbar_visible"):
                values.pop(retired, None)
            values["main_rect"] = list(self.overlay.main_rect)
            values["window_rect"] = list(self.overlay.subtitle_view.preference)
        elif (self.root.winfo_ismapped() and self.root.state() == "normal"
                and self.root.winfo_width() > 1 and self.root.winfo_height() > 1
                and not self.overlay.windows.transition_pending):
            values["window_rect"] = list(self.overlay.window_rectangle(for_preferences=True))
        elif "window_rect" in self._preference_snapshot:
            values["window_rect"] = self._preference_snapshot["window_rect"]
        if self.microphone_selector is not None:
            values["microphone_name"] = self.microphone_selector.preference_name()
            values["microphone_host_api"] = self.microphone_selector.preference_host_api()
        if values == self._preference_snapshot:
            return
        try:
            self.preferences.save(values)
        except OSError:
            self._logger.exception("Could not save preferences")
        else:
            self._preference_snapshot = values

    def restore_defaults(self, page: str) -> None:
        pages = {"Appearance", "Microphone", "Engine"} if self.desktop else {"Appearance", "General", "More"}
        if page not in pages:
            raise ValueError(f"Unknown settings page: {page}")
        if self.closing or self._destroyed or (page in {"General", "Microphone", "Engine"}
                                               and not self.can_change_microphone()):
            return
        if self.preferences is None and self.microphone_selector is not None:
            self.preferences = Preferences()
        defaults = SubtitleViewState()
        overlay = self.overlay
        if page == "Appearance":
            for key in ("show_russian", "text_outline", "auto_outline_color", *NUM_FIELDS, *COLOR_FIELDS):
                setattr(self.state, key, getattr(defaults, key))
            self.state.captions = replace(self.state.captions, layout=defaults.captions.layout)
            if self.desktop:
                from .desktop_geometry import Screen

                overlay.subtitle_view.reset(Screen.at(overlay.main_rect))
            else:
                overlay.set_opacity(defaults.opacity)
        elif page == "Microphone":
            self.state.auto_start = defaults.auto_start
            if self.microphone_selector is not None:
                overlay.inputs = self.select_microphone(None)
        elif page == "Engine":
            self.state.translation_mode = defaults.translation_mode
            self.state.translation_runtime = None
            self.state.captions = replace(defaults.captions, layout=self.state.captions.layout)
        elif page == "More":
            for key, toggle in (("borderless", overlay.toggle_borderless),
                                ("topmost", overlay.toggle_topmost)):
                if getattr(self.state, key) != getattr(defaults, key):
                    toggle()
            self.state.toolbar_visible = defaults.toolbar_visible
            overlay._sync_toolbar()

            def position_after_layout() -> None:
                if self.closing or self._destroyed:
                    return
                overlay.set_position("bottom")
                self.root.after_idle(self.save_preferences)

            def reset_geometry() -> None:
                if self.closing or self._destroyed:
                    return
                overlay.restore_geometry((self.root.winfo_x(), self.root.winfo_y(), 900, 0))
                self.root.after_idle(position_after_layout)

            self.root.after_idle(reset_geometry)
        else:
            self.state.auto_start = defaults.auto_start
            self.state.captions = replace(defaults.captions, layout=self.state.captions.layout)
            if self.microphone_selector is not None:
                self.select_microphone(None)
        if self.desktop:
            overlay.changed()
            self.save_preferences()
            return
        overlay.render()
        # Frame changes finish at idle; save after their geometry reconciliation.
        if page != "More":
            self.root.after_idle(self.save_preferences)

    def can_change_microphone(self) -> bool:
        return not (
            self.closing
            or self._session_active()
            or self.state.preparing
            or self.state.stopping
        )

    def refresh_microphones(self) -> MicrophoneSelectorSnapshot:
        if self.microphone_selector is None:
            raise RuntimeError("Microphone selection is not available in this mode.")
        if not self.can_change_microphone():
            return self.microphone_selector.snapshot()
        snapshot = self.microphone_selector.refresh()
        self._resolve_input_warning(snapshot)
        if snapshot.query_error_type is not None:
            self._logger.warning(
                "Input device enumeration failed; type=%s",
                snapshot.query_error_type,
            )
        return snapshot

    def select_microphone(self, device_index: int | None) -> MicrophoneSelectorSnapshot:
        if self.microphone_selector is None:
            raise RuntimeError("Microphone selection is not available in this mode.")
        if not self.can_change_microphone():
            return self.microphone_selector.snapshot()
        if not self.controller.set_device_index(device_index):
            return self.microphone_selector.snapshot()
        snapshot = self.microphone_selector.select(device_index)
        self._resolve_input_warning(snapshot)
        self._logger.info(
            "Input device selection changed; mode=%s; index=%s",
            "default" if device_index is None else "explicit",
            "none" if device_index is None else device_index,
        )
        return snapshot

    def _resolve_input_warning(self, snapshot: MicrophoneSelectorSnapshot) -> None:
        if not snapshot.problem and self.state.latest_error.startswith(MICROPHONE_FAILURE):
            self.state.latest_error = ""

    @staticmethod
    def _model_setup_message(report: InstalledAssetsReport) -> str:
        missing = ", ".join(status.model_id for status in report.missing_models)
        return (
            f"Model setup required: {missing}. Model root: "
            f"{display_path(report.model_root)}. Required model files were not found "
            "or failed validation. Run the offline installer again, then choose "
            "Recheck model assets in Settings."
        )

    def refresh_model_assets(self) -> InstalledAssetsReport:
        if self.model_assets is None:
            raise RuntimeError("Model asset checks are not available in this mode.")
        if self.state.checking_assets:
            return self.model_assets.snapshot()
        return self._show_model_report(self.model_assets.refresh())

    def recheck_model_assets(self) -> None:
        """Hash on explicit request only. Keep window events and live capture responsive."""
        assets = self.model_assets
        if assets is None or self.closing or self.state.checking_assets:
            return
        # refresh publishes one immutable report. No Tk calls from this thread.
        check = threading.Thread(target=assets.refresh, kwargs={"verify": True},
                                 name="subtitle-asset-check", daemon=True)
        check.start()
        self.state.checking_assets = True

        def finish() -> None:
            if self.closing:
                return
            if check.is_alive():
                self.root.after(100, finish)
                return
            self.state.checking_assets = False
            self._show_model_report(assets.snapshot())

        self.root.after(100, finish)

    def _show_model_report(self, report: InstalledAssetsReport) -> InstalledAssetsReport:
        if self._session_active() or self.state.stopping:
            # The presence of files on disk describes the next launch. Do not
            # knock a running worker out of its listening or cancellation state.
            self.overlay.render()
            return report
        if report.ready:
            if self.state.status == "Model setup required":
                self.state.set_status("Ready")
            if self.state.latest_error.startswith("Model setup required:"):
                self.state.latest_error = ""
        else:
            self.state.set_status("Model setup required")
            self.state.latest_error = self._model_setup_message(report)
        self.overlay.render()
        return report

    def _open_path(self, path: Path, *, directory: bool = True) -> None:
        try:
            if directory:
                path.mkdir(parents=True, exist_ok=True)
            opener = getattr(os, "startfile", None)
            if opener is None:
                raise OSError("Opening folders is supported only on Windows.")
            opener(str(path.resolve(strict=True)))
        except (OSError, RuntimeError) as exc:
            self.state.latest_error = f"Unable to open {path}: {sanitize_message(exc)}"
            self.overlay.render()

    def open_model_folder(self) -> None:
        if self.model_assets is not None:
            self._open_path(self.model_assets.snapshot().model_root)

    def export_logs(self):
        # The usual exit metrics are only logged after Tk closes. Include
        # the latest available counters even when exporting during class.
        metrics = {"gui": asdict(self.controller.metrics.snapshot())}
        if isinstance(self.controller, LiveProcessOverlayController) and self.controller.last_summary:
            result = self.controller.last_summary.result
            metrics["audio"] = asdict(result.vad.metrics)
            metrics["translation"] = asdict(result.subtitle_metrics)
        current = Path(self.state.srt_path) if self.state.srt_path else None
        return start_export(self.srt_directory, current, metrics, self.dump_diagnostics(), self.controller.running)

    def dump_diagnostics(self) -> bool:
        from ..diagnostic_logging import configure_diagnostic_logging
        from ..fault_diagnostics import dump_threads
        # Retry if the logs folder was unavailable at launch.
        if isinstance(self.controller, DemoOverlayController):
            configure_diagnostic_logging(filename="demo.log")
        else:
            configure_diagnostic_logging()
        if not dump_threads():
            return False
        request = getattr(self.controller, "request_diagnostics", None)
        if callable(request):
            request()
        self._logger.info("Thread diagnostics saved; active engine dump requested if available")
        return True

    def open_model_instructions(self) -> None:
        path = (
            bundled_resource_path("model-assets-setup.md")
            if is_frozen()
            else Path(__file__).resolve().parents[3] / "docs" / "model-assets-setup.md"
        )
        self._open_path(path, directory=False)

    def open_subtitles_folder(self) -> None:
        directory = Path(self.state.srt_path).parent if self.state.srt_path else self.srt_directory
        self._open_path(directory)

    def _srt_skipped(self) -> None:
        if not self.state.srt_error:
            self.state.srt_error = SRT_SKIPPED

    def _srt_failure(self, source: bool) -> None:
        self._logger.exception("SRT saving failed; source_only=%s", source,
                               extra={"sensitive_text": self._caption_texts()})
        self.exit_code = 2
        # Each archive reports its first failure once per session, independently.
        if self.state.srt_error and self.state.srt_error != SRT_SKIPPED:
            self.state.srt_error = "SRT saving failed for both Russian and bilingual captions."
        else:
            self.state.srt_error = (
                "SRT saving failed for Russian captions." if source else "SRT saving failed for bilingual captions."
            )

    def start(self) -> None:
        if self.closing or self._destroyed or self._session_active():
            return
        # A finished demo/thread can still have queued tail captions. Save them
        # to the previous session before resetting indices and opening a new SRT.
        self._consume_events(limit=self.controller.events.capacity + 1)
        # An explicit retry may expose a newer preflight failure. Do not let a
        # previous session's fatal latch overwrite that actionable diagnosis.
        self._fatal_message = ""
        if self.model_assets is not None:
            report = self.refresh_model_assets()
            if not report.ready:
                self.overlay.set_running(False)
                self.overlay.render()
                return
        if self.microphone_selector is not None:
            try:
                selected = self.microphone_selector.validate_selection()
            except AudioDeviceError as exc:
                self._logger.warning(
                    "Input device validation failed; type=%s", type(exc).__name__
                )
                self.state.set_status("Ready")
                self.state.latest_error = (
                    f"{MICROPHONE_FAILURE}{sanitize_message(exc)}"
                )
                self.overlay.set_running(False)
                self.overlay.render()
                return
            if not self.controller.set_device_index(
                self.microphone_selector.selected_index,
                selected if self.microphone_selector.selected_index is not None else None,
            ):
                self.state.set_status("Ready")
                self.state.latest_error = (
                    "Unable to change the microphone while a subtitle session is running."
                )
                self.overlay.set_running(False)
                self.overlay.render()
                return
        self._logger.info("Subtitle session start requested")
        if isinstance(self.controller, LiveProcessOverlayController):
            self.controller.set_translation_mode(self.state.translation_mode)
            self.controller.set_caption_engine(smart_segments=self.state.captions.smart_segments,
                                               pretranslate=self.state.captions.pretranslate)
        self.progress = SessionProgress(self.clock())
        try:
            started = self.controller.start()
        except Exception as exc:
            self._handle_callback_exception(type(exc), exc, exc.__traceback__)
            return
        if not started:
            self.state.set_status("Stopping...")
            self.state.latest_error = "The previous subtitle session is still shutting down."
            self.overlay.set_running(self._session_active())
            return
        self.shutdown = ShutdownProgress()
        self._queue_fatal_seen = False
        self._account_display_reset()
        self.state.begin_session()
        if self.desktop:
            self.overlay.start_session()
        # Use the same recording ID for the GUI log, worker log and both SRTs.
        worker_id = self.controller.config.session_id if isinstance(self.controller, LiveProcessOverlayController) else None
        recording = UUID(worker_id) if worker_id else uuid4()
        self._logger.info("Subtitle archive opened; session=%s", recording.hex)
        self.archive = CaptionArchive(self.srt_directory, self._srt_failure, on_invalid=self._srt_skipped,
                                      session_id=recording)
        if self.archive.bilingual is not None:
            self.state.srt_path = str(self.archive.bilingual.path)
        self.overlay.set_running(True)
        self.overlay.render()

    def stop(self) -> None:
        if not self.controller.running:
            self._consume_events()
            return
        self._logger.info("Subtitle session stop requested")
        now = self.clock()
        self.shutdown.begin(now)
        self.progress.request_stop(self.state, now)
        self.controller.request_stop("user requested stop")
        self.overlay.set_running(True)
        self.overlay.render()

    def _account_display_reset(self) -> None:
        queue, metrics = self.state.reading, self.controller.metrics
        metrics.manual_skipped_displays += len(queue.pending)
        metrics.pending_displays = 0
        if queue.current and (getattr(self.overlay.subtitle_view, "has_next_page", False)
                              or getattr(self.overlay.subtitle_view, "growing", False)
                              or self.clock() - queue.started < MIN_HOLD):
            metrics.manual_interrupted_displays += 1

    def clear(self) -> None:
        self._account_display_reset()
        self.state.clear()
        self.overlay.render()

    @property
    def close_started_at(self) -> float | None:
        return self.shutdown.started_at

    def close(self) -> None:
        if self.closing:
            return
        self._logger.info("Application close requested")
        self.closing = True
        try:
            self.save_preferences()
        except Exception:
            self._logger.exception("Could not save preferences during shutdown")
        self.shutdown.begin(self.clock())
        self.state.set_status("Stopping...")
        try:
            if self.instance_lease is not None:
                self.instance_lease.begin_close()
            self.overlay.set_running(self._session_active(), closing=True)
            close_popover = getattr(self.overlay, "close_popover", None)
            if callable(close_popover):
                close_popover()
        finally:
            try:
                self.controller.close()
            finally:
                self.root.after(self.ui_poll_ms, self._poll_close)

    def _check_shutdown(self, now: float) -> None:
        """Bound an explicit Stop just like closing, even during model preparation."""
        action = self.shutdown.action_due(running=self.controller.running, now=now)
        if action is not None:
            self.exit_code = 2
            if action == "terminate":
                timeout = "Shutdown timed out after 35 seconds; terminating the engine."
                self._fatal_message = self._fatal_message or timeout
                self._logger.error(timeout)
            else:
                self._logger.error("Engine still alive after terminate; requesting kill")
            self.shutdown.execute(self.controller, action, now)
        if self.controller.running and self.shutdown.terminate_started_at is not None:
            self.state.set_status("Stopping...")
            self.state.latest_error = self._fatal_message
            self.overlay.render()

    def _poll_close(self) -> None:
        if self._destroyed:
            return
        try:
            if self.clock() - self._preference_check_at >= 1.0:
                self._preference_check_at = self.clock()
                from ..fault_diagnostics import arm_gui_watchdog
                arm_gui_watchdog()
            try:
                self._consume_events()
            except Exception as exc:
                self._handle_callback_exception(type(exc), exc, exc.__traceback__)
            if not self._session_active():
                dispose = getattr(self.controller, "dispose", None)
                if callable(dispose):
                    dispose()
                self._account_display_reset()
                self._logger.info("Background session stopped; destroying GUI")
                self.root.destroy()
                self._destroyed = True
                return
            self._check_shutdown(self.clock())
        finally:
            # Keep checking even if rendering or cleanup raises. Never hide the
            # window while its owned engine is still alive.
            if not self._destroyed:
                self.root.after(self.ui_poll_ms, self._poll_close)

    def _consume_event(self, event: GuiEvent) -> bool:
        if isinstance(event, ChineseClause):
            view = self.overlay.subtitle_view
            if (not self.closing and not self._fatal_message and self.state.listening
                    and view is not None and view.fits_clause(event.text, self.state.waiting_words(event.index))):
                queue = self.state.reading
                now = self.clock()
                if (queue.current and queue.leading is None
                        and getattr(view, "rendered_ids", self.state.visible_ids)[1] == queue.current.index):
                    queue.update_page(view.page_text, now)
                self.state.show_clause(event.index, event.text, now)
            return False
        if isinstance(event, PreparingEvent):
            self._logger.info("%s", event.message)
        elif isinstance(event, TranslationRuntimeEvent):
            runtime = event.runtime
            self._logger.info(
                "Translation device=%s; layers=%d/%d; reason=%s",
                runtime.device or "recovering", runtime.layers, runtime.total_layers,
                runtime.reason.value if runtime.reason else "none",
            )
        elif isinstance(event, ModelsReadyEvent):
            self._logger.info(
                "Models ready; vad_seconds=%.3f; asr_seconds=%.3f; translation_seconds=%.3f; device=%s",
                event.vad_prepare_seconds, event.asr_prepare_seconds,
                event.translation_prepare_seconds, event.translation_device,
            )
        elif isinstance(event, ListeningEvent):
            self._logger.info("Microphone listening started")
        elif isinstance(event, SegmentErrorEvent):
            self._logger.warning(
                "Segment infrastructure failure; segment=%d; stage=%s; error=%s",
                event.index, event.stage, event.message,
                extra={"sensitive_text": self._caption_texts()},
            )
            if event.stage == "backlog":
                self.controller.metrics.skipped_translations += 1
            else:
                self.controller.metrics.failed_segments += 1
        elif isinstance(event, SessionFinishedEvent):
            self._logger.info(
                "Subtitle session finished; succeeded=%s; reason=%s; successful=%d; failed=%d; metrics=%s",
                event.succeeded, event.stop_reason, event.successful_subtitles,
                event.failed_subtitles, event.metrics,
            )
        elif isinstance(event, StoppedEvent):
            self._logger.info("Subtitle session stopped; reason=%s", event.reason)
        elif isinstance(event, FatalErrorEvent):
            self._logger.error(
                "Background session reported a fatal error; error=%s", event.message,
                extra={"sensitive_text": self._caption_texts()},
            )
            self.exit_code = 2
            if not self._fatal_message:
                self._fatal_message = event.message
        # A final event can precede a stalled native cleanup. The disabled
        # Stop button must not leave the overlay waiting forever in that case.
        if isinstance(event, (SessionFinishedEvent, StoppedEvent, FatalErrorEvent)) and self.controller.running:
            self.shutdown.begin(self.clock())
        before = self.state.reading.skipped
        subtitle_added = apply_session_event(
            self.state, self.progress, event,
            running=self._session_active(), closing=self.closing,
            fatal_message=self._fatal_message,
        )
        if isinstance(event, RussianPreview):
            self.controller.metrics.preview_updates += 1
        elif subtitle_added and isinstance(event, RussianConfirmed):
            self.controller.metrics.confirmed_sources += 1
            if self.archive and self.archive.save(event.index, event.start_seconds, event.end_seconds, event.text):
                self.controller.metrics.archived_sources += 1
        elif subtitle_added and isinstance(event, SubtitleEvent):
            metrics = self.controller.metrics
            metrics.received_translations += 1
            if self.archive and self.archive.save(event.index, event.start_seconds, event.end_seconds,
                                                  event.russian_text, event.chinese_text):
                metrics.archived_bilingual += 1
            queue = self.state.reading
            if not queue.pending or queue.pending[-1].index != event.index:
                # The teacher cleared this source while it was in translation.
                metrics.manual_skipped_displays += 1
            if queue.skipped != before:
                metrics.auto_skipped_displays += queue.skipped - before
                self._logger.warning("Severe display backlog; skipped=%d; pending=%d",
                                     queue.skipped - before, len(queue.pending))
            metrics.pending_displays = len(queue.pending)
            metrics.display_queue_high_watermark = max(metrics.display_queue_high_watermark, len(queue.pending))
        return subtitle_added

    def _consume_events(self, *, limit: int = 128) -> None:
        for event in self.controller.events.drain(limit=limit):
            self._consume_event(event)
        poll_process = getattr(self.controller, "poll_process", None)
        if callable(poll_process):
            for event in poll_process():
                self._consume_event(event)
        fatal_message = self.controller.events.fatal_message
        if not callable(poll_process) and fatal_message and not self._queue_fatal_seen:
            self._logger.error("GUI event transport failure; error=%s", fatal_message)
            self._queue_fatal_seen = True
            self.exit_code = 2
            self._fatal_message = self._fatal_message or fatal_message
            self.state.set_status("Fatal error")
            self.state.latest_error = fatal_message
            self.controller.request_stop("GUI event transport failure")
        if self._fatal_message:
            self.state.cancel_clause()
            self.state.set_status("Fatal error")
            self.state.latest_error = self._fatal_message
        elif self.state.stopping and not self._session_active():
            self.state.set_status("Stopped")
        self._advance_display()

    def _advance_display(self) -> None:
        queue = self.state.reading
        view = self.overlay.subtitle_view
        metrics = self.controller.metrics
        now = self.clock()
        # A cancellation can leave the failed cue's page on screen for one poll.
        rendered = getattr(view, "rendered_ids", self.state.visible_ids)[1]
        current_visible = (queue.current is not None and queue.leading is None
                           and rendered == queue.current.index)
        more = current_visible and bool(getattr(view, "has_next_page", False))
        if queue.current and current_visible:
            queue.update_page(getattr(view, "page_text", queue.current.chinese_text), now)
        growing = current_visible and getattr(view, "growing", False)
        # Only pace a clause actually painted in a previous poll. If both
        # messages were drained together the first available paint is final.
        if queue.leading and queue.pending and queue.leading_since is None and rendered != queue.leading.index:
            queue.leading = None
        lead = queue.leading
        expanding = (lead is not None and queue.leading_since is not None and bool(queue.pending)
                     and rendered == lead.index == queue.pending[0].index
                     and not getattr(view, "has_next_page", False)
                     and queue.pending[0].chinese_text.startswith(lead.chinese_text))
        since = queue.leading_since if expanding and queue.leading_since is not None else queue.started
        if growing or expanding:
            busy = len(queue.pending) > int(expanding) or self.state.awaiting_translation
            due = queue.expansion_due(now, since,
                                      reading_units(lead.chinese_text) if lead else queue.units, busy=busy)
            if growing and due:
                retained = view.page_text
                view.complete_page()
                queue.update_page(view.page_text, self.clock(), painted=True, retained=retained, since=since)
            if growing or not due:
                self.overlay.set_running(self._session_active(), closing=self.closing)
                return
        turned = bool(more and queue.current and queue.due(now, more_pages=True))
        if turned:
            view.next_page()
            metrics.page_turns += 1
        shown = None if more else queue.advance(now, incoming=self.state.awaiting_translation)
        metrics.pending_displays = len(queue.pending)
        self.overlay.set_running(self._session_active(), closing=self.closing)
        if queue.leading:
            if getattr(view, "has_next_page", False):
                # Resizing hid some of the clause. Do not credit time that
                # the reader could only see part of it.
                queue.leading_since = None
            elif queue.leading_since is None:
                queue.leading_since = self.clock()
        if (not turned and not shown) or queue.current is None:
            return
        rendered_at = self.clock()
        queue.update_page(getattr(view, "page_text", queue.current.chinese_text), rendered_at, painted=True,
                          retained=lead.chinese_text if expanding and lead else "",
                          since=since)
        if shown is not None:
            metrics.displayed_subtitles += 1
            metrics.render_latencies.add(max(0., rendered_at - shown.received_at))
            if (self.state.show_russian and
                    getattr(view, "rendered_ids", self.state.visible_ids) != (shown.index, shown.index)):
                metrics.alignment_mismatches += 1

    def poll(self) -> None:
        if self.closing or self._destroyed:
            return
        try:
            now = self.clock()
            if self.shutdown.started_at is not None:
                self._check_shutdown(now)
            if now - self._preference_check_at >= 1.0:
                self._preference_check_at = now
                self.save_preferences()
                from ..fault_diagnostics import arm_gui_watchdog
                arm_gui_watchdog()
                self.progress.refresh(self.state, now)
            expected = self.ui_poll_ms / 1_000.0
            self.controller.metrics.mainloop_delays.add(
                max(0.0, now - self._last_heartbeat - expected)
            )
            self._last_heartbeat = now
            if self.instance_lease is not None:
                try:
                    if self.instance_lease.take_activation():
                        self.overlay.reveal()
                except Exception:
                    # A Windows activation failure must not stop live subtitles.
                    self._logger.exception("Unable to reveal the existing subtitle window")
            self._consume_events()
        finally:
            # The host invokes report_callback_exception on failure. Arrange the
            # next tick first so that stop/death events can still be consumed.
            if not self.closing and not self._destroyed:
                self.root.after(self.ui_poll_ms, self.poll)

    def run(self, *, auto_start: bool) -> int:
        self._logger.info("GUI mainloop starting")
        self.root.after(self.ui_poll_ms, self.poll)
        if auto_start:
            self.root.after(0, self.start)
        self.root.mainloop()
        self._logger.info("GUI mainloop exited")
        return self.exit_code


def _state_from_args(args: argparse.Namespace) -> SubtitleViewState:
    saved = getattr(args, "saved_preferences", {})
    return SubtitleViewState(
        captions=CaptionOptions.load(saved.get("captions")),
        opacity=args.opacity,
        text_opacity=getattr(args, "text_opacity", 1.0),
        text_outline=bool(getattr(args, "text_outline", False)),
        text_color=getattr(args, "text_color", None),
        outline_color=getattr(args, "outline_color", DEFAULT_OUTLINE_COLOR),
        auto_outline_color=getattr(args, "auto_outline_color", False),
        chinese_font_size=args.chinese_font_size,
        russian_font_size=args.russian_font_size,
        show_russian=args.show_russian,
        topmost=args.topmost,
        borderless=args.borderless,
        auto_start=getattr(args, "auto_start", True),
    )


def _print_gui_summary(snapshot: GuiMetricsSnapshot) -> None:
    print("GUI summary")
    print(f"  Events enqueued/dequeued: {snapshot.events_enqueued}/{snapshot.events_dequeued}")
    print(
        f"  Event queue high-water/final/capacity: "
        f"{snapshot.event_queue_high_watermark}/{snapshot.event_queue_final_depth}/"
        f"{snapshot.event_queue_capacity}"
    )
    print(f"  Event queue overflows: {snapshot.event_queue_overflows}")
    print(f"  Displayed/failed subtitles: {snapshot.displayed_subtitles}/{snapshot.failed_segments}")
    print(f"  Skipped displays (auto/manual): {snapshot.auto_skipped_displays}/{snapshot.manual_skipped_displays}")
    print(f"  Received/archived RU: {snapshot.confirmed_sources}/{snapshot.archived_sources}")
    print(f"  Received/archived ZH: {snapshot.received_translations}/{snapshot.archived_bilingual}")
    print(f"  Display queue peak/pending: {snapshot.display_queue_high_watermark}/{snapshot.pending_displays}")
    print(f"  Automatic display skip rate: {snapshot.auto_skip_fraction:.2%}")
    print(f"  Interrupted displays (auto/manual): {snapshot.auto_interrupted_displays}/{snapshot.manual_interrupted_displays}")
    print(
        "  Render latency average/median/P95: "
        f"{snapshot.average_render_latency_seconds:.3f}/"
        f"{snapshot.median_render_latency_seconds:.3f}/"
        f"{snapshot.p95_render_latency_seconds:.3f} s"
    )
    print(
        f"  Mainloop maximum heartbeat delay: "
        f"{snapshot.maximum_mainloop_delay_seconds:.3f} s"
    )


def _run_gui(
    state: SubtitleViewState,
    controller: Any,
    args: argparse.Namespace,
    *,
    microphone_selector: MicrophoneSelectorModel | None = None,
    model_assets: InstalledAssets | None = None,
) -> int:
    root: Any
    desktop = os.name == "nt"
    if desktop:
        from .desktop_host import WindowsHost
        root = WindowsHost()
    else:
        import tkinter as tk
        from .dpi import configure_dpi
        configure_dpi()
        root = tk.Tk()
    try:
        runtime = GuiRuntime(
            root,
            state,
            controller,
            desktop=desktop,
            ui_poll_ms=args.ui_poll_ms,
            microphone_selector=microphone_selector,
            model_assets=model_assets,
            instance_lease=getattr(args, "instance_lease", None),
            srt_directory=getattr(args, "srt_dir", None),
            preferences=getattr(args, "preferences", None),
            saved_preferences=getattr(args, "saved_preferences", None),
        )
        exit_code = runtime.run(auto_start=args.auto_start)
    finally:
        if desktop:
            root.destroy()
    _print_gui_summary(controller.metrics.snapshot())
    return exit_code


def _overlay_demo(args: argparse.Namespace) -> int:
    state = _state_from_args(args)
    state.ui_language = args.language or preferred_language()
    controller = DemoOverlayController(duration=args.duration)
    return _run_gui(state, controller, args)


def _live_overlay(args: argparse.Namespace) -> int:
    args.preferences = Preferences()
    try:
        saved = args.preferences.load()
    except (OSError, ValueError):
        diagnostic_logger().exception("Could not read preferences; using defaults")
        saved = {}
        # Preserve a malformed file for diagnosis until the user resets defaults.
        args.preferences = None
    args.saved_preferences = saved
    explicit: set[str] = getattr(args, "explicit_options", set())
    for key in (*BOOL_FIELDS, *NUM_FIELDS, *COLOR_FIELDS):
        if key in saved and key not in explicit:
            setattr(args, key, saved[key])
    state = _state_from_args(args)
    state.toolbar_visible = getattr(args, "toolbar_visible", True)
    state.ui_language = args.language or saved.get("ui_language") or preferred_language()
    state.translation_mode = args.translation_device or saved.get("translation_mode", "auto")
    selector = None if args.replay else MicrophoneSelectorModel(args.device)
    if args.replay:
        # Replays cannot change a user's microphone choice or start-up policy.
        args.preferences = None
    if selector and "device" not in explicit and saved.get("microphone_name"):
        if not selector.restore_name(saved["microphone_name"], saved.get("microphone_host_api", "")):
            diagnostic_logger().warning("Saved microphone missing or ambiguous; waiting for selection")
        args.device = selector.selected_index
    controller = LiveProcessOverlayController(
        LiveWorkerConfig(
            device_index=args.device,
            duration=args.duration,
            audio_queue_size=args.audio_queue_size,
            segment_queue_size=args.segment_queue_size,
            vad_threshold=args.vad_threshold,
            negative_threshold=args.negative_threshold,
            min_silence_ms=args.min_silence_ms,
            speech_pad_ms=args.speech_pad_ms,
            pre_roll_ms=args.pre_roll_ms,
            min_segment_ms=args.min_segment_ms,
            max_segment_seconds=args.max_segment_seconds,
            glossary=args.glossary,
            replay=args.replay.resolve(strict=True) if args.replay else None,
        )
    )
    exit_code = _run_gui(
        state,
        controller,
        args,
        microphone_selector=selector,
        model_assets=InstalledAssets(),
    )
    _log_live_exit_metrics(controller)
    if controller.last_summary is not None:
        _print_live_worker_summary(controller.last_summary)
    result = controller.last_result
    return max(exit_code, 2 if result is not None and result.errors else 0)


def _log_live_exit_metrics(controller: LiveProcessOverlayController) -> None:
    """Log aggregate exit metrics without recording subtitle or audio content."""

    logger = diagnostic_logger()
    gui = controller.metrics.snapshot()
    logger.info(
        "Session exit metrics; gui_events=%d/%d; gui_queue=%d/%d; "
        "gui_overflow=%d; displayed_failed=%d/%d; render_p95=%.3f; heartbeat=%.3f",
        gui.events_enqueued,
        gui.events_dequeued,
        gui.event_queue_high_watermark,
        gui.event_queue_capacity,
        gui.event_queue_overflows,
        gui.displayed_subtitles,
        gui.failed_segments,
        gui.p95_render_latency_seconds,
        gui.maximum_mainloop_delay_seconds,
    )
    summary = controller.last_summary
    logger.info(
        "Caption display metrics; skipped_auto_manual=%d/%d; auto_skip_fraction=%.6f; "
        "interrupted_auto_manual=%d/%d; page_turns=%d; alignment_mismatches=%d; "
        "ru_received_saved=%d/%d; zh_received_saved=%d/%d; display_peak_pending=%d/%d",
        gui.auto_skipped_displays, gui.manual_skipped_displays, gui.auto_skip_fraction,
        gui.auto_interrupted_displays, gui.manual_interrupted_displays, gui.page_turns,
        gui.alignment_mismatches, gui.confirmed_sources, gui.archived_sources,
        gui.received_translations, gui.archived_bilingual, gui.display_queue_high_watermark, gui.pending_displays,
    )
    if summary is not None:
        result = summary.result
        vad = result.vad.metrics
        metrics = result.subtitle_metrics
        logger.info(
            "Live session exit metrics; duration=%.3f; subtitles=%d/%d; "
            "audio_blocks=%d/%d; audio_queue=%d/%d; segment_queue=%d/%d; "
            "dropped_gaps_status_backlog=%d/%d/%d/%d; skipped_segments=%d; rtf_p95=%.3f; "
            "ru_latency_p95=%.3f; zh_latency_p95=%.3f; loads=%d/%d/%d/%d; "
            "workers=%s/%s; microphone=%s; asr_empty=%d; abandoned_segments=%d; "
            "asr_p95=%.3f; mt_p95=%.3f",
            vad.session_seconds,
            metrics.successful_segments,
            metrics.failed_segments,
            vad.captured_blocks,
            vad.processed_blocks,
            vad.queue_high_watermark,
            vad.queue_capacity,
            metrics.queue_high_watermark,
            metrics.queue_capacity,
            vad.dropped_blocks,
            vad.sequence_gaps,
            vad.portaudio_status_count,
            metrics.backlog_failures,
            metrics.skipped_segments,
            metrics.p95_rtf,
            metrics.p95_russian_latency_seconds,
            metrics.p95_chinese_latency_seconds,
            summary.vad_session_creation_count,
            summary.asr_model_load_count,
            summary.translation_tokenizer_load_count,
            summary.translation_model_load_count,
            vad.worker_exited,
            metrics.worker_exited,
            vad.microphone_closed,
            vad.empty_transcripts,
            metrics.abandoned_segments,
            metrics.p95_asr_seconds,
            metrics.p95_translation_seconds,
        )


def _print_live_worker_summary(summary: LiveWorkerSummary) -> None:
    result = summary.result
    vad = result.vad.metrics
    metrics = result.subtitle_metrics
    print("Live pipeline summary")
    print(f"  Stop reason: {result.vad.stop_reason}")
    print(f"  Session duration: {vad.session_seconds:.3f} s")
    print(f"  Detected segments: {vad.detected_segments}")
    print(f"  Captured/processed blocks: {vad.captured_blocks}/{vad.processed_blocks}")
    print(f"  Successful/failed subtitles: {metrics.successful_segments}/{metrics.failed_segments}")
    print(f"  Audio queue high-water/capacity: {vad.queue_high_watermark}/{vad.queue_capacity}")
    print(f"  Segment queue high-water/capacity: {metrics.queue_high_watermark}/{metrics.queue_capacity}")
    print(f"  Dropped blocks/sequence gaps: {vad.dropped_blocks}/{vad.sequence_gaps}")
    print(f"  PortAudio status events: {vad.portaudio_status_count}")
    print(f"  Segment backlog failures: {metrics.backlog_failures}")
    print(f"  Segments skipped due to backlog: {metrics.skipped_segments}")
    print(f"  Empty ASR results / abandoned translations: {vad.empty_transcripts}/{metrics.abandoned_segments}")
    print(f"  ASR/translation P95: {metrics.p95_asr_seconds:.3f}/{metrics.p95_translation_seconds:.3f} s")
    print(
        f"  Queue wait average/median/P95: {metrics.average_queue_wait_seconds:.3f}/"
        f"{metrics.median_queue_wait_seconds:.3f}/{metrics.p95_queue_wait_seconds:.3f} s"
    )
    print(
        f"  Processing average/median/P95: {metrics.average_processing_seconds:.3f}/"
        f"{metrics.median_processing_seconds:.3f}/{metrics.p95_processing_seconds:.3f} s"
    )
    print(
        f"  RTF average/median/P95: {metrics.average_rtf:.3f}/"
        f"{metrics.median_rtf:.3f}/{metrics.p95_rtf:.3f}"
    )
    print(
        f"  RU latency average/median/P95: {metrics.average_russian_latency_seconds:.3f}/"
        f"{metrics.median_russian_latency_seconds:.3f}/{metrics.p95_russian_latency_seconds:.3f} s"
    )
    print(
        f"  ZH latency average/median/P95: {metrics.average_chinese_latency_seconds:.3f}/"
        f"{metrics.median_chinese_latency_seconds:.3f}/{metrics.p95_chinese_latency_seconds:.3f} s"
    )
    print(
        f"  Model load counts (VAD/ASR/tokenizer/translation): "
        f"{summary.vad_session_creation_count}/{summary.asr_model_load_count}/"
        f"{summary.translation_tokenizer_load_count}/{summary.translation_model_load_count}"
    )
    print(
        f"  Model load seconds (VAD/ASR/translation): {summary.vad_load_seconds:.3f}/"
        f"{summary.asr_load_seconds:.3f}/{summary.translation_load_seconds:.3f}"
    )
    print(f"  Translation runtime: {summary.translation_device}, {summary.translation_dtype}")
    print(f"  Workers exited (VAD/subtitle): {vad.worker_exited}/{metrics.worker_exited}")
    print(f"  Microphone released: {vad.microphone_closed}")
