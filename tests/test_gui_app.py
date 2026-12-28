from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from unittest.mock import Mock

from live_subtitles.audio.recording import AudioDevice, AudioDeviceError
from live_subtitles import diagnostic_logging
from live_subtitles.cli import build_parser, main
from live_subtitles.subtitles import SrtSession
from live_subtitles.gui import app
from live_subtitles.gui.controller import GuiEventQueue, GuiMetrics
from live_subtitles.gui.events import (
    FatalErrorEvent, ListeningEvent, RussianConfirmed, RussianPreview,
    SegmentErrorEvent, StoppedEvent, SubtitleEvent,
)
from live_subtitles.gui.microphone_selector import MicrophoneSelectorModel
from live_subtitles.installed_assets import InstalledAssetsReport, AssetProblem
from live_subtitles.gui.state import SubtitleViewState


class FakeOverlay:
    def __init__(self, _root: object, _state: object, **callbacks: object) -> None:
        self.callbacks = callbacks
        self.subtitle_view = SimpleNamespace(has_next_page=False)
        self.render_count = 0
        self.running_states: list[tuple[bool, bool]] = []
        self.settings_panel = None
        self.state = _state
        self.running = False
        self.closing = False
        self.on_start = callbacks["on_start"]
        self.on_stop = callbacks["on_stop"]

    def render(self) -> None:
        self.render_count += 1

    def set_running(self, running: bool, *, closing: bool = False) -> None:
        self.running_states.append((running, closing))
        self.running = running
        self.closing = closing
        self.render()


class FakeRoot:
    def __init__(self) -> None:
        self.after_calls: list[tuple[int, object]] = []
        self.destroyed = False

    def after(self, delay: int, callback: object) -> None:
        self.after_calls.append((delay, callback))

    def destroy(self) -> None:
        self.destroyed = True


class FakeController:
    def __init__(self) -> None:
        self.running = False
        self.events = GuiEventQueue()
        self.metrics = GuiMetrics(self.events)
        self.started = 0
        self.stop_reasons: list[str] = []
        self.device_indexes: list[int | None] = []
        self.pending_events: list[object] = []
        self.terminated = 0
        self.killed = 0
        self.disposed = 0
        self.tail_pending = False

    @property
    def shutdown_complete(self) -> bool:
        return not self.running and not self.tail_pending

    def poll_process(self) -> tuple[object, ...]:
        events = tuple(self.pending_events)
        self.pending_events.clear()
        return events

    def terminate(self) -> None:
        self.terminated += 1

    def kill(self) -> None:
        self.killed += 1

    def dispose(self) -> None:
        self.disposed += 1

    def start(self) -> bool:
        if self.running:
            return False
        self.running = True
        self.started += 1
        return True

    def request_stop(self, reason: str) -> None:
        self.stop_reasons.append(reason)

    def close(self) -> None:
        self.stop_reasons.append("window closed")

    def set_device_index(self, device_index: int | None, selected_device: AudioDevice | None = None) -> bool:
        if self.running:
            return False
        self.device_indexes.append(device_index)
        return True


@pytest.fixture
def isolated_subtitle_directory(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    monkeypatch.setattr(app, "subtitle_directory", lambda: tmp_path / "subtitles")
    return tmp_path / "subtitles"


@pytest.fixture(autouse=True)
def use_isolated_subtitle_directory(isolated_subtitle_directory: Path) -> None:
    pass


@pytest.fixture
def runtime(monkeypatch: pytest.MonkeyPatch) -> tuple[app.GuiRuntime, FakeRoot, FakeController]:
    monkeypatch.setattr(app, "SubtitleOverlay", FakeOverlay)
    root = FakeRoot()
    controller = FakeController()
    return app.GuiRuntime(root, SubtitleViewState(), controller, ui_poll_ms=50), root, controller


def test_gui_module_import_does_not_create_tk_root() -> None:
    sources = "\n".join(
        Path(module.__file__).read_text(encoding="utf-8")
        for module in (__import__("live_subtitles.gui.events", fromlist=["x"]), __import__("live_subtitles.gui.state", fromlist=["x"]), __import__("live_subtitles.gui.controller", fromlist=["x"]))
    )
    assert "tk.Tk()" not in sources
    assert "import tkinter" not in sources


@pytest.mark.parametrize("page", ["Appearance", "General", "More"])
def test_reset_page_preserves_other_pages_and_language(runtime, page):
    gui, root, controller = runtime
    gui.state.opacity = 0.2
    gui.state.text_opacity = 0.3
    gui.state.chinese_font_size = 50
    gui.state.show_russian = True
    gui.state.toolbar_visible = False
    gui.state.ui_language = "ru"
    gui.preferences = Mock()
    gui.overlay = Mock(settings_panel=None)
    gui.select_microphone = Mock()
    gui.microphone_selector = Mock()
    gui.save_preferences = Mock()
    root.after_idle = lambda callback: callback()
    root.winfo_x = lambda: 20
    root.winfo_y = lambda: 30
    gui.restore_defaults(page)
    assert gui.state.ui_language == "ru"
    if page == "Appearance":
        assert gui.state.opacity == SubtitleViewState().opacity
        assert gui.state.text_opacity == 1
        assert gui.state.chinese_font_size == 34
        assert not gui.state.show_russian
        assert not gui.state.toolbar_visible
    else:
        assert gui.state.opacity == 0.2
        assert gui.state.text_opacity == 0.3
        assert gui.state.chinese_font_size == 50
        assert gui.state.show_russian
        assert gui.state.toolbar_visible == (page == "More")
    assert gui.select_microphone.call_count == (1 if page == "General" else 0)
    assert gui.overlay.restore_geometry.call_count == (1 if page == "More" else 0)
    gui.save_preferences.assert_called_once()


@pytest.mark.parametrize(
    "saved, height",
    [({"window_rect": [20, 30, 900, 280]}, 0),
     ({"window_rect": [20, 30, 900, 230]}, 230),
     ({"window_rect": [20, 30, 900, 280], "auto_start": True}, 280)],
)
def test_legacy_default_height_migrates_to_content_height(monkeypatch, saved, height):
    overlay = Mock()
    monkeypatch.setattr(app, "SubtitleOverlay", lambda *_args, **_kwargs: overlay)
    app.GuiRuntime(FakeRoot(), SubtitleViewState(), FakeController(), ui_poll_ms=50,
                   saved_preferences=saved)
    overlay.restore_geometry.assert_called_once_with((20, 30, 900, height))


def test_reset_input_does_not_change_active_session(runtime):
    gui, root, controller = runtime
    controller.running = True
    gui.select_microphone = Mock()
    gui.restore_defaults("General")
    gui.select_microphone.assert_not_called()


@pytest.mark.parametrize("command", ["overlay-demo", "live-overlay"])
def test_gui_command_help_starts_without_window(command: str, capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc_info:
        main([command, "--help"])
    assert exc_info.value.code == 0
    assert "usage:" in capsys.readouterr().out


@pytest.mark.parametrize(
    "argv",
    [
        ["overlay-demo", "--opacity", "-0.01"],
        ["overlay-demo", "--text-opacity", "1.01"],
        ["overlay-demo", "--history-lines", "101"],
        ["overlay-demo", "--chinese-font-size", "10"],
        ["overlay-demo", "--russian-font-size", "99"],
        ["overlay-demo", "--ui-poll-ms", "10"],
    ],
)
def test_gui_cli_bounds_are_enforced(argv: list[str]) -> None:
    with pytest.raises(SystemExit):
        build_parser().parse_args(argv)


def test_gui_cli_accepts_independent_opacity_extremes_and_outline() -> None:
    parser = build_parser()
    args = parser.parse_args([
        "overlay-demo", "--background-opacity", "0", "--text-opacity", "1", "--text-outline",
    ])
    state = app._state_from_args(args)
    assert state.background_opacity == 0 and state.text_opacity == 1 and state.text_outline
    args = parser.parse_args(["overlay-demo", "--opacity", "1", "--text-opacity", "0", "--no-text-outline"])
    state = app._state_from_args(args)
    assert state.background_opacity == 1 and state.text_opacity == 0 and not state.text_outline


def test_start_does_not_duplicate_background_session(runtime: tuple[app.GuiRuntime, FakeRoot, FakeController]) -> None:
    gui, _root, controller = runtime
    gui.start()
    gui.start()
    assert controller.started == 1


def test_live_runtime_uses_cli_selection_for_first_start(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(app, "SubtitleOverlay", FakeOverlay)
    root = FakeRoot()
    controller = FakeController()
    selector = MicrophoneSelectorModel(6, enumerate_devices=lambda: [AudioDevice(6, "Input", 1, 48_000.0, True)])
    gui = app.GuiRuntime(
        root,
        SubtitleViewState(),
        controller,
        ui_poll_ms=50,
        microphone_selector=selector,
    )
    gui.start()
    assert controller.device_indexes == [6]
    assert controller.started == 1


def test_system_default_is_initial_selection_when_cli_device_is_omitted() -> None:
    args = build_parser().parse_args(["live-overlay"])
    assert args.device is None


def test_live_overlay_passes_cli_device_to_selector(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: list[MicrophoneSelectorModel | None] = []

    class Controller:
        def __init__(self, _config: object) -> None:
            self.last_summary = None
            self.last_result = None

    def run_tk(
        _state: object,
        _controller: object,
        _args: object,
        *,
        microphone_selector: MicrophoneSelectorModel | None = None,
        model_assets: object | None = None,
    ) -> int:
        captured.append(microphone_selector)
        return 0

    monkeypatch.setattr(app, "LiveProcessOverlayController", Controller)
    monkeypatch.setattr(app, "_run_tk", run_tk)
    monkeypatch.setattr(app, "_log_live_exit_metrics", lambda _controller: None)
    monkeypatch.setattr(app.Preferences, "load", lambda _self: {})
    args = build_parser().parse_args(["live-overlay", "--device", "12"])
    assert app._live_overlay(args) == 0
    assert captured[0] is not None
    assert captured[0].selected_index == 12


@pytest.mark.parametrize(
    "saved, options, expected",
    [
        ({}, [], True),
        ({"auto_start": False}, [], False),
        ({"auto_start": True}, ["--no-auto-start"], False),
        ({"auto_start": False}, ["--auto-start"], True),
    ],
)
def test_live_overlay_autostart_uses_preference_unless_explicit(monkeypatch, saved, options, expected):

    monkeypatch.setattr(app.Preferences, "load", lambda _self: saved)
    controller = Mock(last_summary=None, last_result=None)
    monkeypatch.setattr(app, "LiveProcessOverlayController", lambda _config: controller)
    monkeypatch.setattr(app, "_log_live_exit_metrics", lambda _controller: None)
    launch = Mock(return_value=0)
    monkeypatch.setattr(app, "_run_tk", launch)
    args = build_parser().parse_args(["live-overlay"] + options)
    args.explicit_options = {"auto_start"} if options else set()

    assert app._live_overlay(args) == 0
    state, _, launch_args = launch.call_args.args
    assert state.auto_start is expected
    assert launch_args.auto_start is expected


def test_overlay_demo_has_no_microphone_selector(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: list[MicrophoneSelectorModel | None] = []

    def run_tk(
        _state: object,
        _controller: object,
        _args: object,
        *,
        microphone_selector: MicrophoneSelectorModel | None = None,
        model_assets: object | None = None,
    ) -> int:
        captured.append(microphone_selector)
        return 0

    monkeypatch.setattr(app, "_run_tk", run_tk)
    args = build_parser().parse_args(["overlay-demo"])
    assert app._overlay_demo(args) == 0
    assert captured == [None]


class FakeModelAssets:
    def __init__(self, reports: list[InstalledAssetsReport]) -> None:
        self.reports = reports
        self.index = 0
        self.refresh_count = 0

    def refresh(self) -> InstalledAssetsReport:
        self.refresh_count += 1
        report = self.reports[min(self.index, len(self.reports) - 1)]
        self.index += 1
        return report

    def snapshot(self) -> InstalledAssetsReport:
        return self.reports[min(max(self.index - 1, 0), len(self.reports) - 1)]


def model_report(tmp_path: Path, *, ready: bool) -> InstalledAssetsReport:
    missing = () if ready else (AssetProblem("asr/streaming.json"),)
    return InstalledAssetsReport(tmp_path / "models", missing)


def test_missing_models_block_start_without_worker_or_microphone(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(app, "SubtitleOverlay", FakeOverlay)
    controller = FakeController()
    models = FakeModelAssets([model_report(tmp_path, ready=False)])
    gui = app.GuiRuntime(
        FakeRoot(),
        SubtitleViewState(),
        controller,
        ui_poll_ms=50,
        model_assets=models,  # type: ignore[arg-type]
    )
    gui.start()
    assert controller.started == 0
    assert controller.device_indexes == []
    assert gui.state.status == "Model setup required"
    assert "pinned" not in gui.state.latest_error.lower()
    assert "offline installer" in gui.state.latest_error
    assert "not included" not in gui.state.latest_error


def test_recheck_success_allows_next_start(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(app, "SubtitleOverlay", FakeOverlay)
    controller = FakeController()
    models = FakeModelAssets(
        [model_report(tmp_path, ready=False), model_report(tmp_path, ready=True)]
    )
    gui = app.GuiRuntime(
        FakeRoot(),
        SubtitleViewState(),
        controller,
        ui_poll_ms=50,
        model_assets=models,  # type: ignore[arg-type]
    )
    gui.start()
    assert controller.started == 1
    assert gui.state.preparing


def test_live_overlay_has_no_online_mode() -> None:
    with pytest.raises(SystemExit):
        build_parser().parse_args(["live-overlay", "--no-offline"])


def test_rechecking_files_does_not_replace_active_session(runtime, tmp_path):
    gui, _, controller = runtime
    gui.model_assets = FakeModelAssets([model_report(tmp_path, ready=False)])
    controller.running = True
    gui.state.set_status("Listening... Example")
    assert not gui.refresh_model_assets().ready
    assert gui.state.listening and not gui.state.latest_error
    gui.state.set_status("Stopping...")
    gui.refresh_model_assets()
    assert gui.state.stopping


def test_explicit_model_check_verifies_content_off_tk_and_recovers(monkeypatch, tmp_path):
    import hashlib
    import json
    import threading
    import time

    monkeypatch.setattr(app, "SubtitleOverlay", FakeOverlay)
    monkeypatch.setattr("live_subtitles.installed_assets.REQUIRED_FILES", {"model"})
    entry = {"path": "model", "bytes": 3, "sha256": hashlib.sha256(b"old").hexdigest()}
    (tmp_path / "manifest.json").write_text(json.dumps({"format": 1, "files": [entry]}))
    model = tmp_path / "model"
    model.write_bytes(b"new")
    entered, release = threading.Event(), threading.Event()
    digest = hashlib.file_digest

    def slow_digest(*args):
        entered.set()
        release.wait(3)
        return digest(*args)

    monkeypatch.setattr(hashlib, "file_digest", slow_digest)
    root = FakeRoot()
    gui = app.GuiRuntime(root, SubtitleViewState(), FakeController(), ui_poll_ms=50,
                         model_assets=app.InstalledAssets(tmp_path))
    models = gui.overlay.callbacks["models"]
    assert models.snapshot().ready and not models.snapshot().verified
    assert not entered.is_set()

    def finish():
        deadline = time.monotonic() + 3
        while gui.state.checking_assets:
            assert time.monotonic() < deadline
            time.sleep(0.005)
            root.after_calls.pop(0)[1]()

    try:
        models.recheck()
        models.recheck()
        assert entered.wait(1) and len(root.after_calls) == 1
        root.after_calls.pop(0)[1]()
        assert gui.state.checking_assets and len(root.after_calls) == 1
    finally:
        release.set()
    finish()
    assert models.snapshot().missing_models == (AssetProblem("model"),)
    assert gui.state.status == "Model setup required"
    model.write_bytes(b"old")
    models.recheck()
    finish()
    assert models.snapshot().verified and gui.state.status == "Ready"
    assert not gui.state.latest_error


def test_invalid_microphone_blocks_start_before_preparing_or_process_creation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(app, "SubtitleOverlay", FakeOverlay)
    root = FakeRoot()
    controller = FakeController()

    def reject() -> list[AudioDevice]:
        raise AudioDeviceError("Input device 99 is unavailable.")

    gui = app.GuiRuntime(
        root,
        SubtitleViewState(),
        controller,
        ui_poll_ms=50,
        microphone_selector=MicrophoneSelectorModel(99, enumerate_devices=reject),
    )
    gui.start()
    assert controller.started == 0
    assert controller.device_indexes == []
    assert gui.state.status == "Ready"
    assert not gui.state.preparing
    assert "selected microphone" in gui.state.latest_error
    assert gui.overlay.running_states[-1] == (False, False)


def test_input_recovery_retires_only_the_resolved_start_warning(monkeypatch):
    monkeypatch.setattr(app, "SubtitleOverlay", FakeOverlay)
    devices = [AudioDevice(42, "USB", 1, 48000, True)]
    selector = MicrophoneSelectorModel(99, enumerate_devices=lambda: devices)
    gui = app.GuiRuntime(FakeRoot(), SubtitleViewState(), FakeController(), ui_poll_ms=50,
                         microphone_selector=selector)
    gui.start()
    assert gui.state.latest_error.startswith("Unable to start with the selected microphone")
    gui.refresh_microphones()
    assert gui.state.latest_error
    gui.select_microphone(42)
    assert not gui.state.latest_error
    devices.clear()
    gui.start()
    assert gui.state.latest_error
    devices.append(AudioDevice(7, "USB", 1, 48000, True))
    gui.refresh_microphones()
    assert selector.selected_index == 7 and not gui.state.latest_error
    gui.state.latest_error = "Fatal engine failure"
    gui.select_microphone(None)
    gui.refresh_microphones()
    assert gui.state.latest_error == "Fatal engine failure"


def test_device_change_is_rejected_while_running_and_applies_after_stop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(app, "SubtitleOverlay", FakeOverlay)
    controller = FakeController()
    selector = MicrophoneSelectorModel(1)
    gui = app.GuiRuntime(
        FakeRoot(),
        SubtitleViewState(),
        controller,
        ui_poll_ms=50,
        microphone_selector=selector,
    )
    controller.running = True
    gui.select_microphone(2)
    assert selector.selected_index == 1
    controller.running = False
    gui.state.set_status("Stopped")
    gui.select_microphone(2)
    assert selector.selected_index == 2
    assert controller.device_indexes == [2]


def test_stop_requests_nonfatal_stop(runtime: tuple[app.GuiRuntime, FakeRoot, FakeController]) -> None:
    gui, _root, controller = runtime
    controller.running = True
    gui.stop()
    assert controller.stop_reasons == ["user requested stop"]
    assert gui.state.status == "Stopping..."


@pytest.mark.parametrize("explicit", [True, False])
def test_stop_recovers_from_a_wedged_engine_without_closing_or_killing_the_next_session(runtime, explicit):
    gui, root, controller = runtime
    now = 10.0
    gui.clock = lambda: now
    gui.start()
    if explicit:
        gui.stop()
    else:
        controller.events.put(StoppedEvent("final cleanup", now))
        gui.poll()
    now += 34
    gui.poll()
    assert not controller.terminated
    gui.stop()
    now += 2
    gui.poll()
    assert controller.terminated == 1
    now += 4
    gui.poll()
    assert controller.killed == 1 and not root.destroyed
    controller.running = False
    gui.poll()
    assert "timed out" in gui.state.latest_error
    gui.start()
    now += 200
    gui.poll()
    assert controller.running and controller.terminated == controller.killed == 1
    assert not gui.state.latest_error


def test_forced_shutdown_does_not_replace_original_failure(runtime):
    gui, _, controller = runtime
    gui.clock = lambda: 10.0
    gui.start()
    controller.events.put(FatalErrorEvent("receiver failed first", 10.))
    gui.poll()
    gui.clock = lambda: 46.0
    gui.poll()
    assert controller.terminated == 1
    controller.running = False
    gui.poll()
    assert gui.state.latest_error == "receiver failed first"


def test_close_is_nonblocking_and_uses_after(runtime: tuple[app.GuiRuntime, FakeRoot, FakeController]) -> None:
    gui, root, controller = runtime
    controller.running = True
    gui.close()
    assert controller.stop_reasons == ["window closed"]
    assert root.after_calls and not root.destroyed


def test_close_destroys_after_background_finishes(runtime: tuple[app.GuiRuntime, FakeRoot, FakeController]) -> None:
    gui, root, controller = runtime
    controller.running = True
    gui.close()
    controller.running = False
    gui._poll_close()
    assert root.destroyed


def test_close_timeout_terminates_then_kills_and_waits_for_exit(runtime: tuple[app.GuiRuntime, FakeRoot, FakeController]) -> None:
    gui, root, controller = runtime
    controller.running = True
    gui.close()
    assert gui.close_started_at is not None
    gui.clock = lambda: gui.close_started_at + 36.0  # type: ignore[assignment]
    gui._poll_close()
    assert gui.exit_code == 2
    assert "timed out" in gui.state.latest_error
    assert controller.terminated == 1
    assert controller.killed == 0
    assert not root.destroyed
    gui._poll_close()
    assert controller.terminated == 1
    gui.clock = lambda: gui.close_started_at + 40.0  # type: ignore[assignment]
    gui._poll_close()
    gui._poll_close()
    assert controller.killed == 1
    assert not root.destroyed
    controller.running = False
    gui._poll_close()
    assert root.destroyed
    assert controller.disposed == 1


@pytest.mark.parametrize("phase", ["silence", "preview", "confirmed", "backlog", "translation"])
def test_chinese_stays_until_replaced_while_listening(runtime, phase):
    gui, _, controller = runtime
    now = 0.
    gui.clock = lambda: now
    controller.events.put(ListeningEvent("test", now))
    controller.events.put(SubtitleEvent(1, "Да.", "是。", .5, .1, .2, 0))
    gui._consume_events()
    assert gui.state.chinese_line == "是。"
    now = 1.
    if phase == "preview":
        controller.events.put(RussianPreview("След", now))
    elif phase != "silence":
        controller.events.put(RussianConfirmed(2, "Следующее.", .5, 1., now))
        if phase in ("backlog", "translation"):
            controller.events.put(SegmentErrorEvent(2, phase, "failed", now))
    gui._consume_events()
    for now in (5., 20., 120.):
        gui._consume_events()
        assert gui.state.chinese_line == "是。"
        assert gui.state.visible_ids[1] == 1
        assert controller.metrics.displayed_subtitles == 1
        if phase == "backlog":
            assert "catching up" in gui.state.latest_error
        elif phase == "translation":
            assert "Segment 2: translation failed" in gui.state.latest_error

    for text in ("Следующая", "", "Следующая фраза"):
        controller.events.put(RussianPreview(text, now))
        gui._consume_events()
        assert gui.state.chinese_line == "是。"
    assert gui.state.preview == "Следующая фраза" and gui.state.russian_line == "Да."
    index = 2 if phase in ("silence", "preview") else 3
    controller.events.put(RussianConfirmed(index, "Следующая фраза.", 119., 120., now))
    gui._consume_events()
    assert gui.state.chinese_line == "是。"
    controller.events.put(SubtitleEvent(index, "Следующая фраза.", "下一句。", 1., .1, .2, now))
    gui._consume_events()
    assert gui.state.chinese_line == "下一句。"
    assert not gui.state.latest_error
    assert controller.metrics.displayed_subtitles == 2


@pytest.mark.parametrize("stop_at", [0., 30.])
def test_stop_keeps_last_pair_until_clear_or_restart(runtime, stop_at):
    gui, _, controller = runtime
    now = 0.
    gui.clock = lambda: now
    gui.start()
    controller.events.put(ListeningEvent("test", now))
    controller.events.put(SubtitleEvent(1, "Да.", "是。", .5, .1, .2, now, 0., .5))
    gui._consume_events()
    path = Path(gui.state.srt_path)
    archived = path.read_bytes()
    assert archived
    now = stop_at
    gui.stop()
    gui._consume_events()
    assert gui.state.stopping and gui.state.chinese_line == "是。"
    controller.running = False
    controller.events.put(StoppedEvent("stop", now))
    gui._consume_events()
    now += 3600.
    gui._consume_events()
    assert gui.state.status == "Stopped"
    assert (gui.state.russian_line, gui.state.chinese_line) == ("Да.", "是。")
    assert controller.metrics.displayed_subtitles == 1
    if stop_at:
        gui.clear()
    else:
        gui.start()
    assert not gui.state.russian_line and not gui.state.chinese_line
    assert path.read_bytes() == archived


def test_stop_waits_for_receiver_tail_without_blank_or_rewinding_russian(runtime):
    gui, _, controller = runtime
    now = 0.
    gui.clock = lambda: now
    gui.start()
    controller.events.put(ListeningEvent("test", now))
    controller.events.put(SubtitleEvent(1, "Раз.", "一。", 1., None, None, now, 0., 1.))
    gui._consume_events()
    now = 30.
    controller.events.put(RussianConfirmed(2, "Два.", 28., 30., now))
    gui._consume_events()
    gui.stop()
    controller.running = False
    controller.tail_pending = True
    now += .02
    gui._consume_events()
    assert gui.state.stopping
    assert (gui.state.russian_line, gui.state.chinese_line) == ("Раз.", "一。")
    now += .5
    controller.tail_pending = False
    controller.pending_events.extend([
        SubtitleEvent(2, "Два.", "二。", 2., None, None, now, 28., 30.),
        StoppedEvent("done", now),
    ])
    gui._consume_events()
    assert gui.state.status == "Stopped" and gui.state.visible_ids == (2, 2)
    now += 120.
    gui._consume_events()
    assert (gui.state.russian_line, gui.state.chinese_line) == ("Два.", "二。")
    assert controller.metrics.displayed_subtitles == 2
    assert Path(gui.state.srt_path).read_text("utf8").count("Два.\n二。") == 1


@pytest.mark.parametrize("tail", ["preview", "failed", "fatal"])
def test_finished_session_pairs_russian_with_last_successful_translation(runtime, tail):
    gui, _, controller = runtime
    now = 0.
    gui.clock = lambda: now
    controller.events.put(ListeningEvent("test", now))
    controller.events.put(SubtitleEvent(1, "Да.", "是。", .5, .1, .2, now))
    gui._consume_events()
    now = 30.
    if tail == "preview":
        controller.events.put(RussianPreview("Нет", now))
    else:
        controller.events.put(RussianConfirmed(2, "Нет.", 29., 30., now))
        controller.events.put(SegmentErrorEvent(2, "translation", "failed", now))
    gui._consume_events()
    assert gui.state.russian_line == "Да." and gui.state.visible_ids == (1, 1)
    controller.events.put(FatalErrorEvent("worker died", now) if tail == "fatal" else StoppedEvent("stop", now))
    gui._consume_events()
    now += 120.
    gui._consume_events()
    assert gui.state.visible_ids == (1, 1)
    assert (gui.state.russian_line, gui.state.chinese_line) == ("Да.", "是。")
    if tail == "fatal":
        assert gui.state.latest_error == "worker died"
    elif tail == "failed":
        assert "translation failed" in gui.state.latest_error
    gui.clear()
    assert not gui.state.russian_line and not gui.state.chinese_line


def test_last_page_is_read_before_switching_without_blocking_archive(runtime, tmp_path):
    gui, _, controller = runtime
    now = 0.
    gui.clock = lambda: now
    gui.srt_directory = tmp_path
    gui.start()
    controller.events.put(SubtitleEvent(1, "Раз.", "第一句。", .5, .1, .2, 0, 0, .5))
    gui._consume_events()
    view = gui.overlay.subtitle_view
    view.has_next_page = True

    def turn():
        view.page_text = "最后一页。"
        view.has_next_page = False

    view.next_page = turn
    controller.events.put(SubtitleEvent(2, "Два.", "第二句。", .5, .1, .2, 2, 1, 1.5))
    now = 20.
    gui._consume_events()
    assert gui.state.russian_line == "Раз." and gui.state.chinese_line == "第一句。"
    assert "第二句。" in Path(gui.state.srt_path).read_text("utf8")
    assert controller.metrics.page_turns == 1 and not view.has_next_page
    now = 21.49
    gui._consume_events()
    assert gui.state.chinese_line == "第一句。"
    now = 21.5
    gui._consume_events()
    assert gui.state.chinese_line == "第二句。" and controller.metrics.displayed_subtitles == 2


def test_event_consumption_updates_subtitle_and_render_latency(runtime: tuple[app.GuiRuntime, FakeRoot, FakeController]) -> None:
    gui, _root, controller = runtime
    gui.clock = lambda: 2.0  # type: ignore[assignment]
    controller.events.put(SubtitleEvent(1, "Привет", "你好", 1.0, 0.2, 0.4, 1.5))
    gui._consume_events()
    assert gui.state.chinese_line == "你好"
    assert controller.metrics.snapshot().average_render_latency_seconds == 0.5


def test_burst_archives_immediately_and_drains_paired_captions_after_stop(runtime):
    gui, _, controller = runtime
    now = [0.0]
    gui.clock = lambda: now[0]
    gui.start()
    controller.events.put(ListeningEvent("test", now[0]))
    for i, zh in enumerate(("这是一句需要读完的较长译文。", "好。", "结束。"), 1):
        controller.events.put(SubtitleEvent(i, f"RU {i}", zh, 1.0, None, None, 0.0, i, i + 1))
    gui.poll()
    assert gui.state.russian_line == "RU 1"
    assert gui.state.visible_ids == (1, 1)
    assert "结束。" in Path(gui.state.srt_path).read_text("utf8")
    assert controller.metrics.displayed_subtitles == 1
    controller.running = False
    now[0] = 10
    controller.events.put(StoppedEvent("done", now[0]))
    gui.poll()
    assert gui.state.visible_ids == (2, 2)
    gui.poll()
    assert gui.state.visible_ids == (2, 2)
    now[0] += 1.49
    gui.poll()
    assert gui.state.visible_ids == (2, 2)
    now[0] += .02
    gui.poll()
    assert gui.state.visible_ids == (3, 3)
    assert controller.metrics.displayed_subtitles == 3
    now[0] += 5
    gui.poll()
    assert gui.state.visible_ids == (3, 3)
    assert (gui.state.russian_line, gui.state.chinese_line) == ("RU 3", "结束。")


def test_clear_discards_only_pending_display_and_does_not_replay_old_text(runtime):
    gui, _, controller = runtime
    gui.start()
    for i in (1, 2):
        controller.events.put(timed_subtitle(i, i, i+1))
    gui.poll()
    gui.clear()
    gui.clock = lambda: 20_000.0
    gui.poll()
    assert not gui.state.reading.current and not gui.state.reading.pending
    assert len(Path(gui.state.srt_path).read_text("utf8").strip().split("\n\n")) == 2


def test_clear_keeps_late_translation_in_archive_but_off_screen(runtime):
    gui, _, controller = runtime
    gui.start()
    controller.events.put(RussianConfirmed(1, "Раз.", 1, 2, 2))
    gui.poll()
    gui.clear()
    controller.events.put(SubtitleEvent(1, "Раз.", "一。", .5, .1, .2, 3, 1, 2))
    gui.poll()
    assert not gui.state.reading.pending and not gui.state.chinese_line and not gui.state.russian_line
    assert "Раз.\n一。" in Path(gui.state.srt_path).read_text("utf8")
    controller.events.put(SubtitleEvent(2, "Два.", "二。", .5, .1, .2, 4, 2, 3))
    gui.poll()
    assert gui.state.chinese_line == "二。"
    controller.running = False
    gui.start()
    controller.events.put(SubtitleEvent(1, "Раз.", "一。", .5, .1, .2, 3, 1, 2))
    gui.poll()
    assert gui.state.chinese_line == "一。"


def test_segment_error_keeps_previous_subtitle(runtime: tuple[app.GuiRuntime, FakeRoot, FakeController]) -> None:
    gui, _root, controller = runtime
    controller.events.put(SubtitleEvent(1, "Привет", "你好", 1.0, 0.2, 0.4, 1.0))
    controller.events.put(SegmentErrorEvent(2, "translation", "failed", 1.1))
    gui._consume_events()
    assert gui.state.chinese_line == "你好"
    assert "Segment 2" in gui.state.latest_error


def test_fatal_and_stopped_events_update_status(runtime: tuple[app.GuiRuntime, FakeRoot, FakeController]) -> None:
    gui, _root, controller = runtime
    controller.events.put(StoppedEvent("done", 1.0))
    controller.events.put(FatalErrorEvent("fatal", 2.0))
    gui._consume_events()
    assert gui.state.status == "Fatal error"
    assert gui.state.latest_error == "fatal"
    assert gui.exit_code == 2


def test_controller_source_has_no_tk_calls_and_no_user_path() -> None:
    source = Path(app.__file__).with_name("controller.py").read_text(encoding="utf-8").lower()
    assert "root.after" not in source
    assert ".config(" not in source
    assert "tkinter" not in source
    assert "c:\\users\\" not in source


def test_cli_uses_process_isolation() -> None:
    source = Path(app.__file__).read_text(encoding="utf-8")
    assert "LiveProcessOverlayController(" in source
    assert "write_text(" not in source
    assert "open(" not in source


def test_tk_callback_exception_is_visible_and_requests_safe_stop(
    runtime: tuple[app.GuiRuntime, FakeRoot, FakeController],
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    gui, _root, controller = runtime
    monkeypatch.setattr(diagnostic_logging, "log_directory", lambda: tmp_path)
    monkeypatch.setattr(sys, "stderr", diagnostic_logging.NullTextStream())
    logger = diagnostic_logging.configure_diagnostic_logging()
    try:
        try:
            raise RuntimeError("synthetic callback failure")
        except RuntimeError as exc:
            gui._handle_tk_callback_exception(type(exc), exc, exc.__traceback__)
        content = (tmp_path / "application.log").read_text(encoding="utf-8")
    finally:
        for handler in tuple(logger.handlers):
            if getattr(handler, "_ru_zh_handler", False):
                handler.close()
                logger.removeHandler(handler)
    assert gui.exit_code == 2
    assert gui.state.status == "Fatal error"
    assert "synthetic callback failure" in gui.state.latest_error
    assert controller.stop_reasons == ["GUI callback error"]
    assert "Traceback" in content
    assert "RuntimeError: synthetic callback failure" in content


def test_runtime_installs_tk_callback_exception_handler(
    runtime: tuple[app.GuiRuntime, FakeRoot, FakeController],
) -> None:
    gui, root, _controller = runtime
    assert root.report_callback_exception == gui._handle_tk_callback_exception


def test_dead_worker_restores_primary_button_and_allows_restart(
    runtime: tuple[app.GuiRuntime, FakeRoot, FakeController],
) -> None:
    from live_subtitles.gui.overlay import SubtitleOverlay

    gui, _root, controller = runtime
    gui.start()
    controller.running = False
    controller.pending_events.append(FatalErrorEvent("Worker died; exitcode=23", 1.0))
    gui.poll()
    assert gui.state.status == "Fatal error"
    assert not gui.overlay.running
    # Exercise the actual button dispatcher, not a direct runtime.start call.
    SubtitleOverlay._start_stop(gui.overlay)
    assert controller.started == 2
    assert gui.state.preparing
    assert not gui.state.latest_error


def test_fatal_error_survives_tail_subtitles_and_normal_stop_events(
    runtime: tuple[app.GuiRuntime, FakeRoot, FakeController],
) -> None:
    gui, _root, controller = runtime
    controller.events.put(FatalErrorEvent("engine failure", 1.0))
    controller.events.put(SubtitleEvent(1, "Привет", "你好", 1.0, 0.2, 0.4, 1.1))
    controller.events.put(StoppedEvent("cleanup finished", 1.2))
    gui._consume_events()
    assert gui.state.latest_error == "engine failure"
    assert gui.state.status == "Fatal error"
    assert gui.state.chinese_line == "你好"


def test_normal_stop_keeps_controls_stopping_until_worker_really_exits(
    runtime: tuple[app.GuiRuntime, FakeRoot, FakeController],
) -> None:
    gui, _root, controller = runtime
    gui.start()
    controller.events.put(StoppedEvent("done", 1.0))
    gui.poll()
    assert gui.state.stopping
    assert gui.overlay.running
    assert not gui.can_change_microphone()
    controller.running = False
    controller.pending_events.append(StoppedEvent("worker exited", 1.1))
    gui.poll()
    assert gui.state.status == "Stopped"
    assert not gui.overlay.running
    assert gui.can_change_microphone()


def test_dead_process_with_live_receiver_keeps_controls_and_device_locked(runtime):
    gui, _, controller = runtime
    gui.start()
    controller.running = False
    controller.tail_pending = True
    controller.events.put(StoppedEvent("done", 1.))
    gui.poll()
    assert gui.state.stopping and gui.overlay.running and not gui.can_change_microphone()
    gui.microphone_selector = Mock()
    previous = gui.state.srt_path
    gui.start()
    gui.microphone_selector.validate_selection.assert_not_called()
    assert controller.started == 1 and gui.state.srt_path == previous
    assert not gui.state.latest_error
    controller.tail_pending = False
    gui.poll()
    assert gui.state.status == "Stopped" and not gui.overlay.running and gui.can_change_microphone()


def test_first_session_failure_survives_followup_exit_failure(runtime):
    gui, _, controller = runtime
    controller.events.put(FatalErrorEvent("specific inference failure", 1.))
    controller.pending_events.append(FatalErrorEvent("unexpected process exit", 2.))
    gui.poll()
    assert gui.state.latest_error == "specific inference failure"


@pytest.mark.parametrize("status", ["Ready", "Model setup required"])
def test_retry_preflight_does_not_reveal_failed_russian_tail(runtime, status):
    gui, _, controller = runtime
    gui.start()
    controller.events.put(SubtitleEvent(1, "Да.", "是。", .5, .1, .2, 1., 0., .5))
    controller.events.put(RussianConfirmed(2, "Нет.", 1., 2., 2., "Черновик"))
    controller.events.put(StoppedEvent("done", 3.))
    controller.running = False
    gui.poll()
    assert gui.state.status == "Stopped"
    gui.state.set_status(status)
    assert (gui.state.russian_line, gui.state.chinese_line) == ("Да.", "是。")
    assert gui.state.visible_ids == (1, 1)
    assert set(gui._caption_texts()) == {"Да.", "Нет.", "Черновик", "是。"}


def test_caption_redaction_includes_current_and_queued_entries(runtime):
    gui, _, _ = runtime
    gui.state = SubtitleViewState()
    for i in range(1, 4):
        gui._consume_event(SubtitleEvent(i, f"source{i}", f"translation{i}", 1., None, None, 1.))
    gui.state.reading.advance(1.)
    assert set(gui._caption_texts()) == {f"{kind}{i}" for i in (1, 2, 3) for kind in ("source", "translation")}


@pytest.mark.parametrize("state,mapped,width,height,transition", [
    ("withdrawn", False, 1, 1, False), ("iconic", True, 900, 120, False),
    ("zoomed", True, 1920, 900, False), ("normal", True, 1, 50, False),
    ("normal", True, 900, 1, False), ("normal", True, 900, 150, True)])
def test_transient_or_maximized_geometry_keeps_last_valid_position(runtime, state, mapped, width, height, transition):
    gui, root, _ = runtime
    gui.preferences = Mock()
    root.winfo_ismapped = lambda: True
    root.state = lambda: "normal"
    root.winfo_width = lambda: 900
    root.winfo_height = lambda: 140
    gui.overlay.windows = SimpleNamespace(transition_pending=False)
    gui.overlay.window_rectangle = Mock(return_value=(42, 50, 900, 0))
    gui.save_preferences()
    root.state = lambda: state
    root.winfo_ismapped = lambda: mapped
    root.winfo_width = lambda: width
    root.winfo_height = lambda: height
    gui.overlay.windows.transition_pending = transition
    gui.state.opacity = .3
    gui.save_preferences()
    gui.overlay.window_rectangle.assert_called_once()
    values = gui.preferences.save.call_args.args[0]
    assert values["window_rect"] == [42, 50, 900, 0] and values["opacity"] == .3


def test_failed_preference_capture_does_not_interrupt_close(runtime):
    gui, root, controller = runtime
    gui.save_preferences = Mock(side_effect=RuntimeError("window unavailable"))
    gui.close()
    assert controller.stop_reasons == ["window closed"] and root.after_calls[-1][1] == gui._poll_close


def test_reset_geometry_waits_for_layout_and_stops_after_close(runtime):
    gui, root, _ = runtime
    scheduled = []
    root.after_idle = scheduled.append
    root.winfo_x = root.winfo_y = lambda: 1
    gui.overlay = Mock()
    gui.save_preferences = Mock()
    gui.restore_defaults("More")
    scheduled.pop(0)()
    gui.overlay.restore_geometry.assert_called_once()
    gui.overlay.set_position.assert_not_called()
    gui.closing = True
    scheduled.pop(0)()
    gui.overlay.set_position.assert_not_called()
    gui.save_preferences.assert_not_called()


def test_periodic_gui_failure_preserves_poll_timer(runtime, monkeypatch):
    gui, root, _ = runtime
    gui._preference_check_at = float("-inf")

    def fail(*args):
        raise RuntimeError("periodic refresh failed")

    monkeypatch.setattr(type(gui.progress), "refresh", fail)
    with pytest.raises(RuntimeError, match="periodic refresh"):
        gui.poll()
    assert root.after_calls == [(gui.ui_poll_ms, gui.poll)]


def test_unavailable_diagnostic_watchdog_does_not_stop_poll_or_shutdown(runtime, monkeypatch):
    from live_subtitles import fault_diagnostics
    gui, root, controller = runtime

    def unavailable(*args, **kwargs):
        raise RuntimeError("diagnostic thread unavailable")

    monkeypatch.setattr(fault_diagnostics, "_sink", object())
    monkeypatch.setattr(fault_diagnostics, "_watchdog_failed", False)
    monkeypatch.setattr(fault_diagnostics.faulthandler, "dump_traceback_later", unavailable)
    gui._preference_check_at = float("-inf")
    gui.poll()
    assert root.after_calls == [(gui.ui_poll_ms, gui.poll)] and not controller.stop_reasons
    gui.close()
    gui._preference_check_at = float("-inf")
    gui._poll_close()
    assert root.destroyed


def test_poll_render_failure_preserves_one_timer_and_consumes_later_stop(
    runtime: tuple[app.GuiRuntime, FakeRoot, FakeController],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gui, root, controller = runtime
    gui.start()
    render = gui.overlay.render

    def fail_render() -> None:
        raise RuntimeError("render failed")

    monkeypatch.setattr(gui.overlay, "render", fail_render)
    try:
        gui.poll()
    except RuntimeError as exc:
        gui._handle_tk_callback_exception(type(exc), exc, exc.__traceback__)
    assert len(root.after_calls) == 1
    assert root.after_calls[0][1] == gui.poll
    assert controller.stop_reasons == ["GUI callback error"]
    monkeypatch.setattr(gui.overlay, "render", render)
    controller.running = False
    controller.pending_events.append(StoppedEvent("cleanup", 2.0))
    root.after_calls.pop()[1]()
    assert not gui.overlay.running
    assert len(root.after_calls) == 1
    assert gui.state.latest_error == "GUI error: RuntimeError: render failed"


def test_close_waits_for_receiver_tail_and_logs_failure_before_destroy(
    runtime: tuple[app.GuiRuntime, FakeRoot, FakeController],
) -> None:
    gui, root, controller = runtime
    gui.start()
    gui.close()
    controller.running = False
    controller.tail_pending = True
    gui._poll_close()
    assert not root.destroyed
    assert controller.disposed == 0
    controller.tail_pending = False
    controller.pending_events.append(FatalErrorEvent("worker exitcode=17", 2.0))
    gui._poll_close()
    assert root.destroyed
    assert gui.exit_code == 2
    assert "exitcode=17" in gui.state.latest_error
    assert controller.disposed == 1


def test_close_render_failure_still_requests_stop_and_schedules_cleanup(
    runtime: tuple[app.GuiRuntime, FakeRoot, FakeController],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gui, root, controller = runtime
    gui.start()

    def fail_render() -> None:
        raise RuntimeError("render failure during close")

    monkeypatch.setattr(gui.overlay, "render", fail_render)
    with pytest.raises(RuntimeError):
        gui.close()
    assert controller.stop_reasons == ["window closed"]
    assert root.after_calls[-1][1] == gui._poll_close
    gui.clock = lambda: gui.close_started_at + 36.0
    with pytest.raises(RuntimeError):
        gui._poll_close()
    assert controller.terminated == 1
    assert root.after_calls[-1][1] == gui._poll_close
    assert not root.destroyed


def test_failed_process_start_keeps_error_visible_and_can_retry(
    runtime: tuple[app.GuiRuntime, FakeRoot, FakeController],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gui, _root, controller = runtime
    start = controller.start

    def fail_start() -> bool:
        raise OSError("could not spawn")

    monkeypatch.setattr(controller, "start", fail_start)
    gui.start()
    assert gui.state.status == "Fatal error"
    assert not gui.overlay.running
    assert "could not spawn" in gui.state.latest_error
    monkeypatch.setattr(controller, "start", start)
    gui.start()
    assert gui.state.preparing
    assert not gui.state.latest_error


def test_retry_preflight_error_is_not_overwritten_by_previous_fatal(
    runtime: tuple[app.GuiRuntime, FakeRoot, FakeController],
) -> None:
    gui, _root, _controller = runtime
    gui._consume_event(FatalErrorEvent("old engine failure", 1.0))

    def unavailable() -> list[AudioDevice]:
        raise AudioDeviceError("device disconnected")

    gui.microphone_selector = MicrophoneSelectorModel(99, enumerate_devices=unavailable)
    gui.start()
    gui.poll()
    assert gui.state.status == "Ready"
    assert "device disconnected" in gui.state.latest_error
    assert "old engine failure" not in gui.state.latest_error


@pytest.mark.parametrize("command", ["live-overlay", "overlay-demo"])
def test_secondary_gui_launch_exits_before_constructing_controller(
    command: str, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from live_subtitles.gui import single_instance

    calls: list[str] = []

    def duplicate(*, name):
        calls.append(name)
        return SimpleNamespace(primary=False, close=lambda: calls.append("close"))

    def fail_controller(*args, **kwargs):
        pytest.fail("A second launcher must not construct a controller or open a window")

    monkeypatch.setattr(single_instance, "acquire_instance", duplicate)
    monkeypatch.setattr(app, "LiveProcessOverlayController", fail_controller)
    monkeypatch.setattr(app, "DemoOverlayController", fail_controller)
    assert main([command]) == 0
    assert calls == [command, "close"]


def test_primary_lease_released_when_gui_initialization_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from live_subtitles import cli
    from live_subtitles.gui import single_instance

    released: list[bool] = []
    lease = SimpleNamespace(primary=True, close=lambda: released.append(True))
    monkeypatch.setattr(single_instance, "acquire_instance", lambda **_: lease)
    monkeypatch.setattr(cli, "configure_diagnostic_logging", lambda **kwargs: None)

    def fail_tk(_state, _controller, args):
        assert args.instance_lease is lease
        raise RuntimeError("synthetic Tk startup failure")

    monkeypatch.setattr(app, "_run_tk", fail_tk)
    assert main(["overlay-demo"]) == 1
    assert released == [True]


def test_duplicate_activation_preserves_live_session_and_only_reveals_on_request(
    runtime: tuple[app.GuiRuntime, FakeRoot, FakeController], monkeypatch: pytest.MonkeyPatch,
) -> None:
    gui, root, controller = runtime
    requests = iter((False, True, False))
    calls: list[str] = []
    gui.instance_lease = SimpleNamespace(
        take_activation=lambda: next(requests),
        begin_close=lambda: calls.append("begin close"),
    )
    monkeypatch.setattr(gui.overlay, "reveal", lambda: calls.append("reveal"), raising=False)
    gui.start()
    controller.events.put(SubtitleEvent(1, "Текст", "字幕", 1.0, None, None, 1.0))
    for _ in range(3):
        gui.poll()
    assert calls == ["reveal"]
    assert controller.started == 1 and controller.running
    assert not controller.stop_reasons and gui.state.reading.current.index == 1
    gui.close()
    assert calls == ["reveal", "begin close"]
    assert not root.destroyed


def test_reveal_failure_leaves_running_engine_and_poll_timer_intact(
    runtime: tuple[app.GuiRuntime, FakeRoot, FakeController], monkeypatch: pytest.MonkeyPatch,
) -> None:
    gui, root, controller = runtime
    gui.start()
    gui.instance_lease = SimpleNamespace(take_activation=lambda: True)

    def fail_reveal():
        raise OSError("synthetic shell failure")

    monkeypatch.setattr(gui.overlay, "reveal", fail_reveal, raising=False)
    gui.poll()
    assert controller.running and not controller.stop_reasons
    assert gui.exit_code == 0 and root.after_calls[-1][1] == gui.poll


def timed_subtitle(index: int = 1, start: float = 2.125, end: float = 4.5) -> SubtitleEvent:
    return SubtitleEvent(
        index, "Привет\nмир", "你好\r\n世界", end - start, 8.0, 12.0, 9_999.0,
        start_seconds=start, end_seconds=end,
    )


def test_srt_is_saved_incrementally_with_audio_timing_even_when_russian_is_hidden(runtime) -> None:
    gui, _root, controller = runtime
    gui.start()
    gui.state.show_russian = False
    path = Path(gui.state.srt_path)
    controller.events.put(timed_subtitle())
    controller.events.put(timed_subtitle())
    gui.poll()
    assert controller.running
    assert path.read_text(encoding="utf-8") == (
        "1\n00:00:02,125 --> 00:00:04,500\nПривет мир\n你好 世界\n\n"
    )
    assert not gui.state.srt_error


def test_clear_and_stop_preserve_srt_and_shutdown_saves_tail_before_destroy(runtime) -> None:
    gui, root, controller = runtime
    gui.start()
    controller.events.put(timed_subtitle())
    gui.poll()
    path = Path(gui.state.srt_path)
    original = path.read_bytes()
    gui.clear()
    assert not gui.state.reading.pending and not gui.state.reading.current
    assert path.read_bytes() == original
    assert gui.state.srt_path == str(path)
    gui.close()
    controller.running = False
    controller.pending_events.extend([
        FatalErrorEvent("worker exitcode=17", 50.0), timed_subtitle(2, 7.0, 8.0),
    ])
    gui._poll_close()
    assert root.destroyed
    assert path.read_bytes().startswith(original)
    assert "2\n00:00:07,000 --> 00:00:08,000" in path.read_text(encoding="utf-8")
    assert gui.state.latest_error == "worker exitcode=17"


def test_restart_creates_new_srt_without_overwriting_previous_session(runtime) -> None:
    gui, _root, controller = runtime
    gui.start()
    controller.events.put(timed_subtitle())
    gui.poll()
    first = Path(gui.state.srt_path)
    original = first.read_bytes()
    controller.running = False
    gui.start()
    second = Path(gui.state.srt_path)
    controller.events.put(timed_subtitle(1, 37.0, 38.0))
    gui.poll()
    assert first != second and first.read_bytes() == original
    assert second.read_text(encoding="utf-8").startswith("1\n00:00:37,000 --> 00:00:38,000\n")


def test_immediate_restart_drains_finished_session_into_its_original_srt(runtime) -> None:
    gui, _root, controller = runtime
    gui.start()
    first = Path(gui.state.srt_path)
    controller.events.put(timed_subtitle())
    controller.running = False
    gui.start()
    second = Path(gui.state.srt_path)
    assert first != second
    assert "00:00:02,125 --> 00:00:04,500" in first.read_text(encoding="utf-8")
    assert second.read_bytes() == b""
    controller.events.put(timed_subtitle(1, 20.0, 21.0))
    gui.poll()
    assert second.read_text(encoding="utf-8").startswith("1\n00:00:20,000 --> 00:00:21,000\n")


def test_restart_drains_more_than_one_gui_tick_of_old_captions(runtime) -> None:
    gui, _root, controller = runtime
    gui.start()
    first = Path(gui.state.srt_path)
    for index in range(1, 201):
        assert controller.events.put(timed_subtitle(index, index * 2, index * 2 + 1))
    controller.running = False
    gui.start()
    assert controller.events.size == 0
    assert len(first.read_text(encoding="utf-8").strip().split("\n\n")) == 200
    assert Path(gui.state.srt_path).read_bytes() == b""


def test_srt_creation_failure_keeps_live_captions_and_latches_warning(runtime, monkeypatch) -> None:
    gui, _root, controller = runtime

    def fail_create(_directory, *, session_id=None):
        raise PermissionError("synthetic readonly destination")

    monkeypatch.setattr(SrtSession, "create", fail_create)
    gui.start()
    controller.events.put(timed_subtitle())
    gui.poll()
    assert controller.running and not controller.stop_reasons
    assert gui.state.reading.current.index == 1
    assert gui.state.srt_error == "SRT saving failed for both Russian and bilingual captions."
    assert gui.state.srt_path == "" and gui.exit_code == 2
    gui.clear()
    assert gui.state.srt_error.startswith("SRT saving failed")


def test_srt_write_failure_keeps_completed_cues_and_retries_only_in_new_session(runtime, monkeypatch) -> None:
    gui, _root, controller = runtime
    gui.start()
    controller.events.put(timed_subtitle())
    gui.poll()
    first = Path(gui.state.srt_path)
    original = first.read_bytes()

    def fail_append(*_args):
        raise OSError("synthetic full disk")

    monkeypatch.setattr(gui.archive.bilingual, "append", fail_append)
    controller.events.put(timed_subtitle(2, 5.0, 6.0))
    gui.poll()
    controller.events.put(timed_subtitle(3, 7.0, 8.0))
    gui.poll()
    assert first.read_bytes() == original
    assert gui.state.reading.pending[-1].index == 3
    assert gui.state.srt_error and controller.running
    controller.running = False
    gui.start()
    assert not gui.state.srt_error and gui.state.srt_path != str(first)
    controller.events.put(timed_subtitle())
    gui.poll()
    assert Path(gui.state.srt_path).read_bytes() == original


def test_preview_source_archive_and_delayed_translation_progress_independently(runtime):
    from live_subtitles.gui.events import ListeningEvent

    gui, _, controller = runtime
    gui.start()
    bilingual = Path(gui.state.srt_path)
    source = bilingual.parent / "russian" / bilingual.name
    controller.events.put(RussianPreview("Раз", 0))
    controller.events.put(ListeningEvent("microphone", 0))
    gui.poll()
    assert gui.state.russian_line == "Раз" and not source.read_bytes()
    assert not gui.state.chinese_line and not bilingual.read_bytes()
    assert not gui.state.reading.pending and not gui.controller.metrics.displayed_subtitles
    for index, text in enumerate(("Раз.", "Два.", "Три."), 1):
        controller.events.put(RussianConfirmed(index, text, index, index + .5, index))
    controller.events.put(RussianPreview("Четыре", 4))
    controller.events.put(SubtitleEvent(1, "Раз.", "一。", .5, .1, .2, 5, 1, 1.5))
    controller.events.put(SegmentErrorEvent(2, "backlog", "", 5))
    gui.poll()
    assert gui.state.preview == "Четыре" and gui.state.russian_line == "Раз." and gui.state.chinese_line == "一。"
    assert gui.controller.metrics.skipped_translations == 1
    assert "Два." in source.read_text("utf8") and "Два." not in bilingual.read_text("utf8")
    gui.stop()
    # Stop must keep the original pair open while translation drains.
    controller.events.put(SubtitleEvent(3, "Три.", "三。", .5, .1, .2, 6, 3, 3.5))
    gui.poll()
    assert list(source.parent.glob("*.srt")) == [source]
    assert bilingual.read_text("utf8").endswith("Три.\n三。\n\n")
    assert "00:00:03,000 --> 00:00:03,500" in source.read_text("utf8")


@pytest.mark.parametrize("fail_source", [True, False])
def test_failed_srt_leaves_other_language_archive_writable(runtime, monkeypatch, fail_source):
    gui, _, controller = runtime
    gui.start()
    pair = gui.archive
    failed, surviving = (pair.source, pair.bilingual) if fail_source else (pair.bilingual, pair.source)
    monkeypatch.setattr(failed, "append", Mock(side_effect=OSError("disk full")))
    controller.events.put(RussianConfirmed(1, "Один", 1, 2, 0))
    controller.events.put(SubtitleEvent(1, "Один", "一", 1, .1, .2, 1, 1, 2))
    gui.poll()
    assert gui.exit_code == 2 and gui.state.russian_line == "Один"
    assert failed.path.read_bytes() == b"" and "Один" in surviving.path.read_text("utf8")


def test_archive_failures_in_separate_polls_keep_both_warnings_until_restart(runtime, monkeypatch):
    gui, _, controller = runtime
    gui.start()
    for file in (gui.archive.source, gui.archive.bilingual):
        monkeypatch.setattr(file, "append", Mock(side_effect=OSError("storage full")))
    controller.events.put(RussianConfirmed(1, "Один", 1, 2, 0))
    gui.poll()
    assert gui.state.srt_error == "SRT saving failed for Russian captions."
    controller.events.put(SubtitleEvent(1, "Один", "一", 1, .1, .2, 1, 1, 2))
    gui.poll()
    assert "both Russian and bilingual" in gui.state.srt_error
    assert controller.running and gui.state.chinese_line == "一"
    controller.running = False
    gui.start()
    assert not gui.state.srt_error


def test_missing_audio_timing_is_not_replaced_by_translation_completion(runtime) -> None:
    gui, _root, controller = runtime
    gui.start()
    controller.events.put(SubtitleEvent(1, "Текст", "字幕", 1.0, 5.0, 8.0, 9_999.0))
    gui.poll()
    assert Path(gui.state.srt_path).read_bytes() == b""
    assert gui.state.srt_error and controller.running
    controller.events.put(SubtitleEvent(2, "Дальше", "继续", 1., .1, .2, 10_000., 1., 2.))
    gui.poll()
    assert "继续" in Path(gui.state.srt_path).read_text("utf8")


def test_export_logs_includes_current_subtitles_and_snapshot_without_stopping(runtime, monkeypatch):
    gui, _root, controller = runtime
    gui.start()
    controller.events.put(SubtitleEvent(1, "Текст", "字幕", 1., .1, .2, 1., 1., 2.))
    gui.poll()
    start = Mock()
    monkeypatch.setattr(app, "start_export", start)
    monkeypatch.setattr(gui, "dump_diagnostics", Mock(return_value=True))
    assert gui.overlay.on_export_logs() is start.return_value
    directory, current, metrics, saved, running = start.call_args.args
    assert directory == gui.srt_directory and current == Path(gui.state.srt_path)
    assert metrics["gui"]["archived_bilingual"] == 1
    assert saved and running and controller.running and not controller.stop_reasons
    gui.dump_diagnostics.assert_called_once()


def test_open_subtitles_folder_uses_resolved_output_path(runtime, tmp_path, monkeypatch) -> None:
    gui, _root, _controller = runtime
    gui.srt_directory = tmp_path / "custom captions.with.dots"
    gui.start()
    opened = []
    monkeypatch.setattr(app.os, "startfile", opened.append, raising=False)
    gui.open_subtitles_folder()
    assert opened == [str(gui.srt_directory.resolve(strict=True))]
    args = build_parser().parse_args(["live-overlay", "--srt-dir", str(gui.srt_directory)])
    assert args.srt_dir == gui.srt_directory


@pytest.mark.parametrize("count", [9, 25, 29])
def test_display_backlog_preserves_current_page_and_never_rewrites_archive(runtime, count):
    from live_subtitles.gui.reading import MAX_PENDING

    gui, _, controller = runtime
    now = [0.]
    gui.clock = lambda: now[0]
    state = gui.state
    gui.start()
    controller.events.put(ListeningEvent("test", 0.))
    for i in range(1, count + 1):
        controller.events.put(RussianConfirmed(i, f"Русский {i}.", i, i + 1, now[0]))
        controller.events.put(SubtitleEvent(i, f"Русский {i}.", f"第{i}句", 1., .1, .2, now[0], i, i + 1))
        if i == 1:
            gui.poll()
            gui.overlay.subtitle_view.has_next_page = True
            now[0] = .6
    gui.poll()
    assert state.visible_ids == (1, 1)
    pending = min(MAX_PENDING, count - 1)
    skipped = count - 1 - pending
    assert state.reading.current.index == 1 and len(state.reading.pending) == pending
    path = Path(gui.state.srt_path)
    before = path.read_text(encoding="utf8")
    assert before.count(" --> ") == count and before.count(f"第{count}句") == 1
    assert (path.parent / "russian" / path.name).read_text("utf8").count(" --> ") == count
    metrics = controller.metrics.snapshot()
    assert metrics.auto_skipped_displays == skipped
    assert metrics.archived_bilingual == metrics.archived_sources == metrics.received_translations == count
    assert metrics.auto_skip_fraction == skipped / (1 + skipped)
    assert metrics.pending_displays == metrics.display_queue_high_watermark == pending
    assert metrics.auto_interrupted_displays == metrics.manual_interrupted_displays == 0
    assert metrics.displayed_subtitles == 1 and metrics.manual_skipped_displays == 0
    assert state.chinese_line == "第1句"
    assert f"第{count}句" in gui._caption_texts()
    assert controller.running and controller.started == 1 and controller.stop_reasons == []
    if count == 9:
        gui.overlay.subtitle_view.has_next_page = False
        for i in range(2, count + 1):
            now[0] += 2.
            gui.poll()
            assert state.visible_ids == (i, i)
        assert controller.metrics.pending_displays == 0
    gui.clear()
    metrics = controller.metrics.snapshot()
    assert metrics.pending_displays == 0 and metrics.manual_interrupted_displays == 1
    assert count == metrics.displayed_subtitles + metrics.auto_skipped_displays + metrics.manual_skipped_displays
    assert not gui._caption_texts()
    assert path.read_text(encoding="utf8") == before


def test_restore_caption_preferences_is_page_local_and_preserves_session(runtime):
    from live_subtitles.caption_options import CaptionOptions

    gui, root, controller = runtime
    root.after_idle = lambda callback: callback()
    gui.overlay.set_opacity = Mock()
    gui.state.chinese_font_size = 26
    gui.state.captions = CaptionOptions("single", False, False)
    controller.events.put(SubtitleEvent(1, "Раз.", "第一句", 1., None, None, 0., 0., 1.))
    gui.poll()
    gui.restore_defaults("General")
    assert gui.state.captions == CaptionOptions("single")
    assert gui.state.chinese_font_size == 26 and gui.state.chinese_line == "第一句"
    gui.state.captions = CaptionOptions("single", False, False)
    gui.restore_defaults("Appearance")
    assert gui.state.captions == CaptionOptions("double", False, False)
    assert gui.state.chinese_font_size == 34 and gui.state.chinese_line == "第一句"


def test_render_latency_and_minimum_hold_start_when_paint_finishes(runtime):
    gui, _, controller = runtime
    now = [0.]
    gui.clock = lambda: now[0]
    gui.start()
    seen = []

    def paint():
        seen.append(gui.state.visible_ids)
        now[0] += .075

    gui.overlay.render = paint
    for i in (1, 2):
        controller.events.put(SubtitleEvent(i, "Текст.", str(i), 1., None, .2, 0., i, i+1))
    gui.poll()
    assert seen == [(1, 1)] and gui.state.reading.started == pytest.approx(.075)
    assert controller.metrics.snapshot().average_render_latency_seconds == pytest.approx(.075)
    now[0] = 1.55
    gui.poll()
    assert gui.state.visible_ids == (1, 1)
    gui.poll()
    assert gui.state.visible_ids == (2, 2) and controller.metrics.displayed_subtitles == 2
