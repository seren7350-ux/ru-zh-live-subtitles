"""Native widget integration. No microphone, models, user data, or clipboard access."""
from __future__ import annotations

import gc
import math
import sys
import weakref
from concurrent.futures import Future
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from live_subtitles.audio.recording import AudioDevice
from live_subtitles.gui import artwork, i18n, settings_controls, settings_panel
from live_subtitles.gui.guidance import elapsed_label, issue_action
from live_subtitles.gui.microphone_selector import MicrophoneSelectorModel
from live_subtitles.gui.overlay import ModelPanelCallbacks, MicrophonePanelCallbacks, SubtitleOverlay
from live_subtitles.gui.state import SubtitleEntry, SubtitleViewState
from live_subtitles.installed_assets import AssetProblem, InstalledAssetsReport
from live_subtitles.translation.devices import DEVICE_ENV, TranslationRuntime, Reason


@pytest.mark.parametrize(("seconds", "label"), [
    (None, ""), (-1.0, ""), (math.inf, ""), (0, "00:00"), (61.9, "01:01"), (7205.2, "2:00:05"),
])
def test_elapsed_time_handles_hours_and_invalid_durations(seconds, label):
    assert elapsed_label(seconds) == label


@pytest.mark.parametrize(("problem", "page"), [
    ("Unable to start with the selected microphone: -9999", "General"),
    ("PortAudio error", "General"), ("Model setup required: asr", "Diagnostics"),
    ("Translation is catching up", "Diagnostics"),
    ("Engine exited unexpectedly.", "Diagnostics"),
])
def test_issues_have_a_recovery_destination(problem, page):
    state = SubtitleViewState()
    state.latest_error = problem
    state.srt_error = "SRT saving failed for Russian captions."
    action, destination = issue_action(state)
    assert destination == page and action in i18n.MESSAGES
    state.latest_error = ""
    assert issue_action(state)[1] == "More"


def test_windows_language_uses_primary_id_and_fallback(monkeypatch):
    with monkeypatch.context() as m:
        m.setattr(i18n.sys, "platform", "win32")
        api = SimpleNamespace(GetUserDefaultUILanguage=Mock())
        m.setattr(i18n.ctypes, "WinDLL", lambda name: api, raising=False)
        for lang_id, expected in [(0x0804, "zh"), (0x0419, "ru"), (0x0409, "en"), (0x040c, "en")]:
            api.GetUserDefaultUILanguage.return_value = lang_id
            assert i18n.preferred_language() == expected
        api.GetUserDefaultUILanguage.side_effect = OSError
        assert i18n.preferred_language() == "en"


def test_icons_are_rasterized_at_the_requested_pixel_size():
    for symbol in ("pin", "window", "settings", "mic", "captions", "play", "stop", "check"):
        for size in (16, 24, 48):
            image = artwork.symbol(symbol, size, "#ffffff")
            assert image.startswith(b"\x89PNG\r\n\x1a\n")
            assert int.from_bytes(image[16:20], "big") == int.from_bytes(image[20:24], "big") == size
    with pytest.raises(ValueError):
        artwork.symbol("missing", 18, "#123456")


@pytest.fixture(scope="module")
def interpreter_ref():
    """As in the real application, only one Tcl interpreter owns the UI."""
    tk = pytest.importorskip("tkinter")
    from live_subtitles.gui.dpi import configure_dpi
    configure_dpi()
    try:
        root = tk.Tk()
    except tk.TclError:
        if sys.platform == "win32":
            raise
        pytest.skip("No Tk display on this test host")
    root.withdraw()
    try:
        yield weakref.ref(root)
    finally:
        root.destroy()
        del root
        gc.collect()


@pytest.fixture
def desktop(interpreter_ref, monkeypatch, tmp_path, request):
    import tkinter as tk

    interpreter = interpreter_ref()
    root = tk.Toplevel(interpreter)
    root.withdraw()
    original_scale = root.tk.call("tk", "scaling")
    root.tk.call("tk", "scaling", getattr(request, "param", 96) / 72)
    errors = []
    monkeypatch.setattr(interpreter, "report_callback_exception", lambda *exc: errors.append(exc[1]))
    # These are mapped off-screen. Repositioning and work-area clamping have
    # their own tests. Keep test windows away from the tester's desktop.
    monkeypatch.setattr(settings_panel.SettingsPanel, "_fit_into_workarea", lambda *_: None)
    def place_offscreen(window, _root, px):
        # Tk defaults to the host's screen size. A simulated 192-DPI panel
        # needs 1520 x 1164 even on a smaller Windows CI virtual desktop.
        window.maxsize(px(1000), px(800))
        window.geometry(f"{px(760)}x{px(582)}+-14000+50")

    monkeypatch.setattr("live_subtitles.gui.settings_pages.place_panel", place_offscreen)
    state = SubtitleViewState(topmost=False, position="floating")
    model_report = InstalledAssetsReport(tmp_path, ())
    models = ModelPanelCallbacks(recheck=lambda: model_report, snapshot=lambda: model_report,
                                 open_folder=Mock(), open_instructions=Mock())
    devices = [AudioDevice(3, "Example USB", 2, 48000, True)]
    selector = MicrophoneSelectorModel(enumerate_devices=lambda: devices)
    mic = MicrophonePanelCallbacks(selector.refresh, selector.select, selector.snapshot, lambda: True)
    overlay = SubtitleOverlay(root, state, on_start=Mock(), on_stop=Mock(), on_clear=state.clear,
                              on_exit=Mock(), on_open_subtitles=Mock(), microphone=mic, models=models)
    overlay._initial_fit_pending = False
    overlay.on_restore_defaults = Mock()
    overlay.on_export_logs = Mock(return_value=Future())
    root.geometry("1100x250+-14000+500")
    if not sys.platform == "win32":
        root.deiconify()
    root.update()
    overlay.toggle_settings_panel()
    panel = overlay.settings_panel
    assert panel is not None
    root.update()
    # pytest holds the last test's arguments beyond module teardown. Release
    # them before the interpreter fixture collects Tk objects on its own thread.
    handles = [root, overlay, panel, state]
    try:
        yield handles
    finally:
        overlay.hints.dismiss()
        panel.hints.dismiss()
        root.update_idletasks()
        root.tk.call("tk", "scaling", original_scale)
        # Cancel outstanding widget callbacks before destroying their owners.
        for handle in root.tk.splitlist(root.tk.call("after", "info")):
            root.tk.call("after", "cancel", handle)
        root.destroy()
        handles.clear()
    assert not errors


def _cue(number):
    return SubtitleEntry(number, f"Добрый вечер {number}", f"晚上好 {number}", 10 * number,
                         .1, .6, start_seconds=60 + number)


def test_simple_navigation_and_one_click_source_without_session_mutation(desktop):
    root, overlay, panel, state = desktop
    assert tuple(panel.nav.pages) == ("Appearance", "General", "More", "Diagnostics", "Shortcuts")
    assert not state.show_russian and state.captions.layout == "double"
    assert panel.window.title() == "Settings · Live Subtitles"
    assert not hasattr(state, "session_entries") and not hasattr(panel, "reader")
    state.add_subtitle(_cue(1))
    state.reading.advance(10.)
    state.add_subtitle(_cue(2))
    overlay.set_running(True)
    root.update()
    view = overlay.subtitle_view
    assert view.rendered_ids == (0, 1)
    for enabled in (True, False, True):
        overlay.russian_button.invoke()
        root.update()
        assert state.show_russian is enabled
        assert panel._checks["show_russian"].get() is enabled
        assert view.rendered_ids == ((1, 1) if enabled else (0, 1))
        assert view._texts == ("Добрый вечер 1" if enabled else "", "晚上好 1")
        assert state.reading.current == _cue(1) and list(state.reading.pending) == [_cue(2)]
    assert not overlay.on_start.called and not overlay.on_stop.called


def test_panel_recreation_keeps_caption_and_reuses_slider_elements(desktop):
    root, overlay, panel, state = desktop
    state.add_subtitle(_cue(1))
    state.reading.advance(10.)
    overlay.render()
    root.update()
    elements = set(panel.ui.style.element_names())
    panel.window.destroy()
    overlay.toggle_settings_panel()
    root.update()
    rebuilt = overlay.settings_panel
    assert rebuilt is not panel
    assert set(rebuilt.ui.style.element_names()) == elements
    assert rebuilt.opacity_scale._track is not rebuilt.text_opacity_scale._track
    assert state.reading.current == _cue(1) and overlay.subtitle_view.page_text == "晚上好 1"


def test_combobox_popdown_focus_does_not_break_page_navigation(desktop):
    root, overlay, panel, state = desktop
    panel.select_page("General")
    root.update()
    combo = panel.language_selector
    try:
        combo.tk.call("ttk::combobox::Post", str(combo))
        root.update()
        popdown = combo.tk.call("ttk::combobox::PopdownWindow", str(combo))
        # Force the same internal Tcl listbox focus on headless Windows CI.
        combo.tk.call("focus", "-force", f"{popdown}.f.l")
        assert ".popdown" in str(combo.tk.call("focus"))
        panel.nav.select("Appearance")
        assert panel.nav.active == "Appearance"
        assert state.settings_visible and not overlay.on_stop.called
    finally:
        combo.tk.call("ttk::combobox::Unpost", str(combo))


@pytest.mark.parametrize("transparent", [True, False])
def test_focus_recovery_initializes_settings_and_preserves_active_page(desktop, monkeypatch, transparent):
    root, overlay, original, state = desktop
    original.window.destroy()
    assert not state.settings_visible
    if transparent:
        overlay.set_opacity(0.)
    else:
        overlay.toggle_toolbar()
    chrome = Mock()
    fit = Mock()
    monkeypatch.setattr(settings_panel.theme, "native_chrome", chrome)
    monkeypatch.setattr(settings_panel.SettingsPanel, "_fit_into_workarea", fit)
    event = SimpleNamespace(widget=root)
    overlay._on_root_focus_out(event)
    overlay._on_root_focus(event)
    root.update()
    panel = overlay.settings_panel
    assert panel is not None and panel is not original
    assert panel.is_visible() and state.settings_visible
    chrome.assert_any_call(panel.window)
    assert fit.called and panel.nav.active == "Appearance"
    panel.select_page("General")
    overlay.set_running(True)
    state.add_subtitle(_cue(1))
    state.reading.advance(10.)
    overlay.set_running(True)
    root.update()
    assert overlay.subtitle_view.rendered_ids == (0, 1)
    overlay._recover_controls()
    assert panel.nav.active == "General"


@pytest.mark.parametrize("surface", ["canvas", "_layer", "_hit_layer"] if sys.platform == "win32" else ["canvas"])
@pytest.mark.parametrize("defer_blur", [False, True])
def test_right_click_from_another_window_only_toggles_settings_on_release(desktop, surface, defer_blur):
    root, overlay, panel, state = desktop
    root.deiconify()
    state.add_subtitle(_cue(1))
    state.reading.advance(10.)
    overlay.toggle_toolbar()
    if surface == "_hit_layer":
        overlay.set_opacity(0.)
    root.update()
    panel.hide()
    root.update()
    view = overlay.subtitle_view
    target = view.canvas if surface == "canvas" else getattr(view, surface).window
    assert target is not None and target.winfo_ismapped()
    root.event_generate("<FocusOut>")
    if not defer_blur:
        root.update()
    root.event_generate("<FocusIn>")
    target.event_generate("<ButtonPress-3>", x=10, y=10)
    root.update()
    assert not panel.is_visible() and not state.settings_visible
    target.event_generate("<ButtonRelease-3>", x=10, y=10)
    root.update()
    assert panel.is_visible() and state.settings_visible
    # The second click closes Settings. Both focus changes and both mouse
    # events can arrive during the same pass, before any idle callback runs.
    root.event_generate("<FocusOut>")
    root.event_generate("<FocusIn>")
    target.event_generate("<ButtonPress-3>", x=10, y=10)
    target.event_generate("<ButtonRelease-3>", x=10, y=10)
    root.update()
    assert not panel.is_visible()
    root.event_generate("<FocusOut>")
    root.update()
    root.event_generate("<FocusIn>")
    root.update()
    assert panel.is_visible() and state.settings_visible


def test_interrupted_right_click_does_not_block_explicit_reveal(desktop):
    root, overlay, panel, state = desktop
    root.deiconify()
    overlay.toggle_toolbar()
    root.update()
    panel.hide()
    root.update()
    overlay.subtitle_view.canvas.event_generate("<ButtonPress-3>", x=10, y=10)
    overlay.reveal()
    root.update()
    assert panel.is_visible() and state.settings_visible


def test_destroying_panel_cancels_timers_without_another_tk_poll(desktop, monkeypatch):
    root, overlay, panel, state = desktop
    panel.select_page("Diagnostics")
    root.update()
    panel.diagnostics.export_button.invoke()
    notice = panel.diagnostics._notice_timer
    panel.select_page("More")
    root.update()
    monkeypatch.setattr("live_subtitles.gui.settings_controls.motion_enabled", lambda: True)
    panel.toolbar_button.invoke()
    panel.language_selector.event_generate("<Enter>")
    hint = panel.hints.pending
    panel._defer(panel.toolbar_button.focus_set)
    jobs = {notice, hint, *panel._timers}
    assert None not in jobs and len(jobs) >= 3
    panel.window.destroy()
    assert not jobs.intersection(root.tk.call("after", "info"))
    assert not panel._timers and not state.settings_visible
    overlay.set_running(True)
    root.update()
    assert not overlay.on_stop.called


@pytest.mark.parametrize("dialog", ["color", "reset"])
def test_no_widget_or_preference_updates_after_modal_owner_destroyed(desktop, monkeypatch, dialog):
    root, overlay, panel, state = desktop
    original = state.text_color

    def destroy(*_args, **_kwargs):
        panel.window.destroy()
        return (None, "#abcdef") if dialog == "color" else True

    if dialog == "color":
        monkeypatch.setattr("tkinter.colorchooser.askcolor", destroy)
        panel._choose_color("Text color", "text_color")
    else:
        monkeypatch.setattr("tkinter.messagebox.askyesno", destroy)
        panel._confirm_reset("Appearance", overlay.on_restore_defaults)
    assert state.text_color == original
    overlay.on_restore_defaults.assert_not_called()
    root.update()


def test_shortcut_moves_focus_and_escape_closes_settings(desktop, monkeypatch):
    root, overlay, panel, state = desktop
    selected = panel.nav.buttons["General"]
    focus = Mock()
    monkeypatch.setattr(selected, "focus_set", focus)
    assert panel.nav.activate("General") == "break"
    assert panel.nav.active == "General" and focus.called
    assert panel.window.bind("<Escape>")
    panel.hide()
    root.update()
    assert not state.settings_visible and not overlay.on_stop.called


def test_device_error_details_are_not_duplicated_and_names_fit(desktop):
    root, overlay, panel, state = desktop
    name = "Realtek USB " * 16 + "智能麦克风 07"
    model = MicrophoneSelectorModel(55, enumerate_devices=lambda: [
        AudioDevice(1, name, 2, 48000, True, host_api="Windows WASAPI")])
    panel.microphone = MicrophonePanelCallbacks(model.refresh, model.select, model.snapshot, lambda: True)
    state.latest_error = "Unable to start with the selected microphone: " + model.refresh().status
    overlay.show_input()
    root.update()
    assert not panel.input_error.winfo_manager()
    assert panel.progress_status.cget("text") == "Could not start"
    assert "no longer available" in panel.microphone_status.cget("text")
    assert panel.microphone_combobox.get() == "#55 · Unavailable"
    panel.microphone_combobox.current(1)
    panel._on_microphone_selected()
    label = panel.microphone_combobox.get()
    assert label.startswith("#1 · WASAPI") and "…" in label and label.endswith("(Default)")
    assert panel.ui.body.measure(label) <= panel._picker_width
    assert name in panel.microphone_status.cget("text")
    assert model.selected_index == 1


def test_direct_manipulation_and_page_local_reset(desktop, monkeypatch):
    root, overlay, panel, state = desktop
    s = panel.chinese_scale
    s.begin_drag(SimpleNamespace(x=s._center() + 3))
    assert state.chinese_font_size == 34
    s.drag(SimpleNamespace(x=10000))
    assert state.chinese_font_size == s.value == 72
    s.drag(SimpleNamespace(x=-100))
    assert state.chinese_font_size == 16
    s.variable.set("invalid")
    s.commit()
    assert s.variable.get() == "16"
    s.variable.set("42")
    s.commit()
    assert state.chinese_font_size == 42
    s.variable.set("21")
    s.revert(object())
    assert state.chinese_font_size == 42 and s.variable.get() == "42"
    monkeypatch.setattr(settings_controls, "motion_enabled", lambda: False)
    panel.russian_button.invoke()
    root.update()
    assert state.show_russian and panel.source_options.winfo_manager()
    panel.russian_button.invoke()
    root.update()
    assert not state.show_russian and not panel.source_options.winfo_manager()
    panel.outline_button.invoke()
    root.update()
    assert state.text_outline and panel.manual_options.winfo_viewable()
    panel._swatches[2][0].invoke()
    assert state.text_color == "#ffdf75"
    monkeypatch.setattr("tkinter.colorchooser.askcolor", lambda **_kw: (None, "#AbCdEf"))
    panel.custom.invoke()
    panel.outline_color.invoke()
    assert state.text_color == state.outline_color == "#abcdef"
    panel._checks["auto_outline_color"].set(True)
    panel._set_auto_outline()
    root.update()
    assert state.auto_outline_color and not panel.manual_options.winfo_viewable()
    panel._swatches[0][0].invoke()
    assert state.text_color is None
    panel.text_opacity_scale.jump(0)
    panel.opacity_scale.jump(0)
    root.update()
    assert state.text_opacity == state.opacity == 0
    assert panel.visibility_note.winfo_ismapped()
    overlay.set_opacity(.88)
    state.text_opacity = 1
    state.chinese_font_size = 34
    overlay.render()
    root.update()
    assert s.value == 34 and panel.opacity_scale.value == 88 and panel.text_opacity_scale.value == 100
    assert not panel.visibility_note.winfo_manager()
    decision = Mock(return_value=False)
    monkeypatch.setattr("tkinter.messagebox.askyesno", decision)
    panel._confirm_reset("Appearance", overlay.on_restore_defaults)
    assert decision.call_args.kwargs["default"] == "no"
    overlay.on_restore_defaults.assert_not_called()
    decision.return_value = True
    panel._confirm_reset("Appearance", overlay.on_restore_defaults)
    overlay.on_restore_defaults.assert_called_once_with("Appearance")


def test_toolbar_session_feedback_and_recovery_targets(desktop):
    root, overlay, panel, state = desktop
    assert overlay.renderer.stage.frame.winfo_ismapped()
    panel.select_page("General")
    overlay.start_stop_button.invoke()
    overlay.on_start.assert_called_once()
    for index, stage in enumerate(("Preparing models...", "Preparing voice detection (VAD)",
                                  "Preparing Chinese translation", "Preparing speech recognition (ASR)"), -1):
        state.set_status(stage + " · 2s")
        overlay.set_running(True)
        assert overlay.renderer.stage._content[-1] == panel.ui.image(artwork.preparation, panel.ui.px(12), index)
        assert panel.start_stop_button.cget("text") == "Cancel"
        assert panel.microphone_combobox.instate(["disabled"])
    overlay.start_stop_button.invoke()
    overlay.on_stop.assert_called_once()
    state.set_status("Listening... Example USB")
    overlay.set_running(True)
    assert overlay.time_label.cget("text") == "00:00"
    assert overlay.clock._scheduled
    state.preview = "Добрый день"
    overlay.set_running(True)
    root.update()
    assert not overlay.renderer.stage.frame.winfo_ismapped()
    overlay.toggle_toolbar()
    assert not state.toolbar_visible and not overlay.clock._scheduled
    overlay.toggle_toolbar()
    state.set_status("Stopping...")
    overlay.set_running(True)
    assert panel.start_stop_button.instate(["disabled"])
    state.set_status("Stopped")
    state.clear()
    overlay.set_running(False)
    assert not panel.microphone_combobox.instate(["disabled"])
    panel.microphone_combobox.current(1)
    panel._on_microphone_selected()
    assert "Example USB" in overlay.input_button.cget("text")
    panel.microphone_refresh_button.invoke()
    overlay.input_button.invoke()
    assert panel.nav.active == "General"
    state.latest_error = "Unable to start with the selected microphone: example"
    overlay.render()
    overlay.issue_button.invoke()
    assert panel.nav.active == "General"
    state.latest_error = "Model setup required: missing"
    missing = InstalledAssetsReport(panel.models.snapshot().model_root, (AssetProblem("mt/test"),))
    old = panel.models
    panel.models = ModelPanelCallbacks(old.recheck, lambda: missing, old.open_folder, old.open_instructions)
    overlay.render()
    overlay.issue_button.invoke()
    root.update()
    assert panel.nav.active == "Diagnostics" and "mt/test" in panel.diagnostics.model_status.cget("text")
    panel.models = old
    panel.diagnostics.model_recheck_button.invoke()
    export = panel.diagnostics.export_button
    assert export.cget("text") == panel.tr("Export today’s logs (ZIP)")
    export.invoke()
    assert export.instate(["disabled"])
    export.invoke()
    overlay.on_export_logs.assert_called_once()
    overlay.on_export_logs.return_value.set_exception(OSError("disk full"))
    root.after(120, root.quit)
    root.mainloop()
    assert not export.instate(["disabled"])
    assert panel.diagnostics.notice.cget("text") == panel.tr(
        "Could not export logs. Check disk space and folder permissions.")
    overlay.on_export_logs.return_value = Future()
    overlay.on_export_logs.return_value.set_result(SimpleNamespace(subtitles=True, incomplete=False))
    export.invoke()
    assert panel.diagnostics.notice.winfo_manager() and overlay.on_export_logs.call_count == 2
    assert panel.diagnostics.notice.cget("text") == panel.tr("Today’s logs and subtitles saved to Downloads.")
    state.latest_error = ""
    state.srt_error = "SRT saving failed for bilingual captions."
    overlay.render()
    overlay.issue_button.invoke()
    assert panel.nav.active == "More"
    panel.subtitles_button.invoke()
    assert overlay.on_open_subtitles.called
    state.srt_error = ""
    overlay.render()
    assert not overlay.issue_button.winfo_manager()


@pytest.mark.parametrize("desktop", [96, 144, 192], indirect=True)
def test_device_badge_and_live_fallback(desktop, monkeypatch):
    monkeypatch.delenv(DEVICE_ENV, raising=False)
    root, overlay, panel, state = desktop
    state.begin_session()
    overlay.set_running(True)
    assert not overlay.runtime_button.winfo_manager()
    state.translation_runtime = TranslationRuntime("Vulkan1", "Intel(R) Iris(R) Xe Graphics", 33, 33)
    state.set_status("Listening... Example")
    overlay.set_running(True)
    root.update()
    assert overlay.runtime_button.cget("text") == "GPU"
    assert overlay.runtime_button.winfo_ismapped()
    overlay.runtime_button.invoke()
    root.update()
    assert panel.nav.active == "Diagnostics"
    display = panel.diagnostics.translation
    assert "Intel" in display.heading.cget("text")
    assert "33/33" in display.details.cget("text")
    assert display.picker.instate(["disabled"])
    canvas = panel.nav.pages["Diagnostics"].canvas
    canvas.yview_moveto(1)
    overlay.runtime_button.invoke()
    root.update()
    assert canvas.yview()[0] == 0
    for language in ("zh", "ru", "en"):
        state.ui_language = language
        for width in [520, *map(panel.ui.px, (390, 485, 520, 760))]:
            root.geometry(f"{width}x260+-14000+40")
            overlay.render()
            root.update()
            for button in (overlay.runtime_button, overlay.more_button, overlay.settings_button):
                assert button.winfo_ismapped() and button.winfo_width() >= panel.ui.px(23)
            clock = overlay.time_label
            assert not clock.winfo_ismapped() or clock.winfo_width() >= clock.winfo_reqwidth()
            assert bool(clock.winfo_ismapped()) == (width >= panel.ui.px(330))
    state.translation_runtime = TranslationRuntime("", reason=Reason.DISCONNECTED)
    overlay.set_running(True)
    assert overlay.runtime_button.cget("text") == "…"
    state.translation_runtime = TranslationRuntime("cpu", reason=Reason.DISCONNECTED)
    overlay.set_running(True)
    assert overlay.runtime_button.cget("text") == "CPU"
    assert "Switched to CPU" in display.details.cget("text")
    state.set_status("Stopped")
    overlay.set_running(False)
    assert not overlay.runtime_button.winfo_manager()
    assert display.picker.instate(["readonly"])
    display.picker.current(1)
    display._select(None)
    assert state.translation_mode == "shared"
    state.ui_language = "zh"
    overlay.render()
    assert "核显" in display.picker.get()


@pytest.mark.parametrize("desktop", [240, 288], indirect=True)
def test_minimum_width_at_high_dpi_keeps_stop_badge_settings_and_overflow_usable(desktop, monkeypatch):
    root, overlay, panel, state = desktop
    root.maxsize(panel.ui.px(820), panel.ui.px(500))
    monkeypatch.setattr(overlay.more_menu, "tk_popup", Mock())
    state.begin_session()
    state.set_status("Listening... Example")
    for language in ("zh", "ru", "en"):
        state.ui_language = language
        root.geometry("520x280+-14000+100")
        state.translation_runtime = None
        overlay.set_running(True)
        root.update()
        state.translation_runtime = TranslationRuntime("Vulkan0", "Example", 33, 33)
        overlay.set_running(True)
        root.update()
        for button in (overlay.start_stop_button, overlay.runtime_button, overlay.settings_button, overlay.more_button):
            assert button.winfo_ismapped() and button.winfo_width() >= button.winfo_reqwidth()
        assert not overlay.russian_button.winfo_ismapped() and not overlay.pin_button.winfo_ismapped()
        overlay._show_more()
        assert overlay.more_menu.entrycget(0, "label") == i18n.translate("Show Russian", language)
        overlay.more_menu.invoke(0)
        assert state.show_russian
        overlay._show_more()
        assert overlay.more_menu.entrycget(0, "label") == i18n.translate("Hide Russian", language)
        overlay.more_menu.invoke(0)
        assert not state.show_russian
        pinned = state.topmost
        overlay.more_menu.invoke(1)
        assert state.topmost != pinned
        root.geometry(f"{panel.ui.px(760)}x300+-14000+100")
        root.update()
        assert overlay.russian_button.winfo_ismapped() and overlay.pin_button.winfo_ismapped()
        overlay._show_more()
        assert overlay.more_menu.entrycget(0, "label") == i18n.translate("Clear display", language)


@pytest.mark.parametrize("desktop", [96, 144, 192], indirect=True)
def test_navigation_at_small_and_normal_sizes(desktop):
    root, overlay, panel, state = desktop
    px = panel.ui.px
    root.geometry("520x300+-14000+100")
    root.update()
    for index, language in ((2, "ru"), (1, "zh"), (0, "en")):
        panel.language_selector.current(index)
        panel._change_language()
        root.update()
        assert state.ui_language == language
        assert overlay.settings_button.cget("text") == i18n.translate("Settings", language)
        for button in (overlay.start_stop_button, overlay.russian_button, overlay.more_button,
                       overlay.pin_button, overlay.settings_button):
            assert button.winfo_ismapped() and button.winfo_width() >= px(26)
        panel.window.geometry(f"{px(546)}x{px(320)}+-14000+100")
        root.update()
        for name, button in panel.nav.buttons.items():
            button.invoke()
            root.update()
            page = panel.nav.pages[name]
            assert panel.nav.active == name and page.container.winfo_ismapped()
            assert button.winfo_ismapped()
            assert page.heading.winfo_width() >= page.heading.winfo_reqwidth()
            if page.canvas is not None and page.canvas.yview()[1] < 1:
                start = page.canvas.yview()[0]
                panel.nav._wheel(SimpleNamespace(widget=page.body, delta=-120))
                root.update()
                assert page.canvas.yview()[0] > start
                page.canvas.yview_moveto(0)
        panel.nav.step(1)
        assert panel.nav.active == "Appearance"
        panel.select_page("Appearance")
        panel.nav._reveal(SimpleNamespace(widget=panel.outline_button))
        root.update()
        assert panel.nav.pages["Appearance"].canvas.yview()[0] > 0
        panel.window.geometry(f"{px(760)}x{px(582)}+-14000+100")
        root.update()
        assert (panel.window.winfo_width(), panel.window.winfo_height()) == (px(760), px(582))
        assert not panel.chinese_scale._stacked
        assert panel.nav.pages["Appearance"].canvas.yview() == (0., 1.)
    panel.hide()
    root.update()
    assert not panel.is_visible()
    panel.show()
    root.update()
    assert panel.is_visible()


@pytest.mark.parametrize("desktop", [96, 144, 192], indirect=True)
def test_classroom_controls_at_each_language_and_scale(desktop, monkeypatch):
    monkeypatch.setattr(settings_controls, "motion_enabled", lambda: False)
    root, overlay, panel, state = desktop
    state.set_status("Listening... Example")
    state.translation_runtime = TranslationRuntime("Vulkan0", "Example", 33, 33)
    state.add_subtitle(_cue(1))
    state.reading.advance(10.5)
    root.maxsize(panel.ui.px(1200), panel.ui.px(500))
    root.geometry(f"{panel.ui.px(1100)}x{panel.ui.px(300)}+-14000+200")
    overlay.set_running(True)
    root.update()
    for language in ("zh", "en", "ru"):
        state.ui_language = language
        overlay.render()
        root.update()
        panel.select_page("Appearance")
        for layout in ("single", "double"):
            panel.layout_button.invoke()
            root.update()
            assert state.captions.layout == layout
            assert overlay.subtitle_view._options.layout == layout
            assert overlay.subtitle_view.page_text == "晚上好 1"
            assert panel.layout_button.winfo_width() >= panel.layout_button.winfo_reqwidth()
        panel.select_page("General")
        root.update()
        for name, button in (("smart_segments", panel.segment_button), ("pretranslate", panel.pretranslate_button)):
            assert getattr(state.captions, name)
            assert button.winfo_width() >= button.winfo_reqwidth()
            button.invoke()
            assert not getattr(state.captions, name)
            button.invoke()
            assert getattr(state.captions, name)
        for sequence in ("<F8>", "<Control-comma>", "<Control-h>", "<Control-l>", "<Control-q>",
                         "<F11>", "<Control-space>"):
            assert root.bind(sequence) and panel.window.bind(sequence)
        for sequence in ("<F9>", "<F10>", "<Control-f>", "<Control-Key-1>", "<Control-Key-2>", "<Control-Key-3>"):
            assert not root.bind(sequence) and not panel.window.bind(sequence)
        assert panel.window.bind("<Control-Tab>")
        for button in (overlay.russian_button, overlay.runtime_button, overlay.settings_button, overlay.more_button):
            assert button.winfo_ismapped() and button.winfo_width() >= button.winfo_reqwidth()
        assert not overlay.on_stop.called and not overlay.on_start.called
        assert state.reading.current.index == 1 and not state.reading.pending
