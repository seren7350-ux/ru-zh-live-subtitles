"""Native widget integration. No microphone, models, user data, or clipboard access."""
from __future__ import annotations

import gc
import math
import sys
import weakref
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from live_subtitles.audio.recording import AudioDevice
from live_subtitles.gui import artwork, i18n, settings_controls, settings_panel
from live_subtitles.gui.guidance import issue_action
from live_subtitles.gui.microphone_selector import MicrophoneSelectorModel
from live_subtitles.gui.overlay import ModelPanelCallbacks, MicrophonePanelCallbacks, SubtitleOverlay
from live_subtitles.gui.recent import elapsed_label
from live_subtitles.gui.state import SubtitleEntry, SubtitleViewState
from live_subtitles.installed_assets import AssetProblem, InstalledAssetsReport
from live_subtitles.translation.devices import DEVICE_ENV, TranslationRuntime, Reason


@pytest.mark.parametrize(("seconds", "label"), [
    (None, ""), (-1.0, ""), (math.inf, ""), (0, "00:00"), (61.9, "01:01"), (7205.2, "2:00:05"),
])
def test_elapsed_time_uses_audio_offsets(seconds, label):
    assert elapsed_label(seconds) == label


@pytest.mark.parametrize(("problem", "page"), [
    ("Unable to start with the selected microphone: -9999", "General"),
    ("PortAudio error", "General"), ("Model setup required: asr", "Diagnostics"),
    ("Translation is catching up. Russian captions continue.", "Diagnostics"),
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
    for symbol in ("pin", "window", "settings", "mic", "globe", "history", "copy", "check"):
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
    state = SubtitleViewState(topmost=False, position="floating", history_lines=8)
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
    overlay.on_open_logs = Mock()
    overlay.on_dump_threads = Mock()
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


def test_recent_search_copy_and_uninterrupted_reading(desktop, monkeypatch):
    root, overlay, panel, state = desktop
    assert "General" in panel._pending_pages
    refresh = Mock(wraps=panel.microphone.refresh)
    mic = panel.microphone
    panel.microphone = MicrophonePanelCallbacks(refresh, mic.select, mic.snapshot, mic.can_change)
    overlay.show_recent()
    root.update()
    refresh.assert_not_called()
    reader = panel.reader
    assert reader is not None
    assert reader.copy.instate(["disabled"])
    assert reader.empty.winfo_ismapped() and not reader.follow.winfo_manager()
    assert panel.window.title() == "Recent captions · Live Subtitles"
    state.set_status("Listening... Example USB")
    overlay.set_running(True)
    for index in range(1, 10):
        state.add_subtitle(_cue(index))
    state.reading.advance(100)
    overlay.set_running(True)
    root.update()
    assert len(reader.matches) == state.history_lines
    assert reader.matches[0].index == 2
    assert reader.reader.get("1.0", "1.end") == "01:02"
    assert state.visible_entries[0].index == 1
    reader.query.set("ВЕЧЕР 3")
    root.update()
    assert [cue.index for cue in reader.matches] == [3]
    assert len(reader.reader.tag_ranges("match")) == 2
    reader.query.set("晚上好 4")
    root.update()
    assert [cue.index for cue in reader.matches] == [4]
    copied = []
    monkeypatch.setattr(reader.reader, "clipboard_clear", copied.clear)
    monkeypatch.setattr(reader.reader, "clipboard_append", copied.append)
    reader.copy.invoke()
    assert copied == ["晚上好 4\nДобрый вечер 4"]
    reader.reader.tag_add("sel", "2.0", "2.end")
    reader.copy_text(object())
    assert copied == ["晚上好 4"]
    state.add_subtitle(_cue(10))
    overlay.set_running(True)
    root.update()
    assert reader._paused
    assert reader.reader.get("sel.first", "sel.last") == "晚上好 4"
    panel.language_selector.current(1)
    panel._change_language()
    root.update()
    assert reader.reader.get("sel.first", "sel.last") == "晚上好 4"
    assert reader._paused and reader.follow.winfo_ismapped()
    assert panel.window.title() == "字幕回顾 · 实时字幕"
    reader.latest()
    root.update()
    assert not reader._paused and reader.matches[-1].index == 10
    assert reader.reader.yview()[1] > .99
    reader.reader.yview_moveto(0)
    root.update()
    before = reader.reader.get("1.0", "end")
    state.add_subtitle(_cue(11))
    overlay.set_running(True)
    root.update()
    assert reader.reader.get("1.0", "end") == before
    reader.query.set("does not exist")
    root.update()
    assert not reader.matches
    assert reader.escape(None) == "break"
    root.update()
    assert reader.escape(None) is None and reader.matches[-1].index == 11
    panel.find()
    root.update()
    reader.select_all(None)
    assert reader.reader.tag_ranges("sel")
    state.clear()
    overlay.render()
    root.update()
    assert not reader.matches and "вечер" not in reader.reader.get("1.0", "end")
    overlay.toggle_settings_panel()
    assert panel.nav.active == "Appearance"
    assert reader.reader.get("1.0", "end-1c") == ""
    assert not overlay.on_stop.called


def test_panel_recreation_releases_search_and_reuses_slider_elements(desktop):
    root, overlay, panel, state = desktop
    state.add_subtitle(_cue(1))
    overlay.show_recent()
    root.update()
    reader = panel.reader
    elements = set(panel.ui.style.element_names())
    reader.query.set("вечер")
    pending = reader._pending
    assert reader.query.trace_info() and pending
    panel.window.destroy()
    assert not reader.query.trace_info()
    assert pending not in root.tk.call("after", "info")
    overlay.toggle_settings_panel()
    root.update()
    rebuilt = overlay.settings_panel
    assert rebuilt is not panel
    assert set(rebuilt.ui.style.element_names()) == elements
    assert rebuilt.opacity_scale._track is not rebuilt.text_opacity_scale._track
    overlay.show_recent()
    root.update()
    assert rebuilt.reader.query.get() == ""
    assert len(rebuilt.reader.matches) == 1


def test_combobox_popdown_focus_does_not_break_reader_or_page_navigation(desktop):
    root, overlay, panel, state = desktop
    panel.find()
    root.update()
    combo = panel.language_selector
    try:
        combo.tk.call("ttk::combobox::Post", str(combo))
        root.update()
        popdown = combo.tk.call("ttk::combobox::PopdownWindow", str(combo))
        # Force the same internal Tcl listbox focus on headless Windows CI.
        combo.tk.call("focus", "-force", f"{popdown}.f.l")
        assert ".popdown" in str(combo.tk.call("focus"))
        panel.reader._placeholder()
        panel.nav.select("Appearance")
        assert panel.nav.active == "Appearance"
        assert state.settings_visible and not overlay.on_stop.called
    finally:
        combo.tk.call("ttk::combobox::Unpost", str(combo))


@pytest.mark.parametrize("transparent", [True, False])
def test_focus_recovery_initializes_new_settings_and_keeps_reader_live(desktop, monkeypatch, transparent):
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
    panel.select_page("Recent")
    overlay.set_running(True)
    state.add_subtitle(_cue(1))
    overlay.set_running(True)
    root.update()
    assert [cue.index for cue in panel.reader.matches] == [1]
    overlay._recover_controls()
    assert panel.nav.active == "Recent"


@pytest.mark.parametrize("surface", ["canvas", "_layer", "_hit_layer"] if sys.platform == "win32" else ["canvas"])
@pytest.mark.parametrize("defer_blur", [False, True])
def test_right_click_from_another_window_only_toggles_settings_on_release(desktop, surface, defer_blur):
    root, overlay, panel, state = desktop
    root.deiconify()
    state.add_subtitle(_cue(1))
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
    panel.diagnostics.save_diagnostics()
    notice = panel.diagnostics._notice_timer
    panel.select_page("More")
    root.update()
    monkeypatch.setattr("live_subtitles.gui.settings_controls.motion_enabled", lambda: True)
    panel.toolbar_button.invoke()
    panel.language_selector.event_generate("<Enter>")
    hint = panel.hints.pending
    panel.find()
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


def test_reader_never_reuses_selection_when_sessions_change_between_polls(desktop):
    root, overlay, panel, state = desktop
    state.add_subtitle(_cue(1))
    overlay.show_recent()
    root.update()
    reader = panel.reader
    reader.query.set("вечер")
    root.update()
    reader.select_all(None)
    state.begin_session()
    state.add_subtitle(SubtitleEntry(1, "Москва", "莫斯科", 1, .1, .4))
    overlay.set_running(True)
    root.update()
    assert reader.query.get() == "" and not reader.reader.tag_ranges("sel")
    assert "晚上好" not in reader.reader.get("1.0", "end")
    assert "莫斯科" in reader.reader.get("1.0", "end")


def test_shortcut_moves_focus_and_escape_leaves_reader_open(desktop, monkeypatch):
    root, overlay, panel, state = desktop
    panel.nav.activate("Shortcuts")
    selected = panel.nav.buttons["Recent"]
    focus = Mock(wraps=selected.focus_set)
    monkeypatch.setattr(selected, "focus_set", focus)
    assert panel.nav.activate("Recent") == "break"
    assert panel.nav.active == "Recent" and focus.called
    state.add_subtitle(_cue(1))
    overlay.render()
    reader = panel.reader
    reader.query.set("вечер")
    root.update()
    reader.reader.focus_set()
    assert reader.escape(None) == "break"
    root.update()
    assert panel.is_visible() and reader.query.get() == ""
    reader.localize(keep_tail=True)
    root.update()
    assert reader.reader.yview()[1] == 1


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
    overlay.on_dump_threads.return_value = False
    panel.diagnostics.save_diagnostics()
    assert panel.diagnostics.notice.cget("text") == panel.tr(
        "Could not save diagnostics. Check free space and folder permissions.")
    overlay.on_dump_threads.return_value = True
    panel.diagnostics.save_diagnostics()
    assert panel.diagnostics.notice.winfo_manager() and overlay.on_dump_threads.called
    assert panel.diagnostics.notice.cget("text") == panel.tr("Diagnostics saved to the logs folder.")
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
        assert not overlay.recent_button.winfo_ismapped() and not overlay.pin_button.winfo_ismapped()
        overlay._show_more()
        assert overlay.more_menu.entrycget(0, "label") == i18n.translate("Recent captions", language)
        pinned = state.topmost
        overlay.more_menu.invoke(1)
        assert state.topmost != pinned
        root.geometry(f"{panel.ui.px(760)}x300+-14000+100")
        root.update()
        assert overlay.recent_button.winfo_ismapped() and overlay.pin_button.winfo_ismapped()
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
        for button in (overlay.start_stop_button, overlay.recent_button, overlay.more_button,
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
        assert panel.nav.active == "Recent"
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


def test_session_history_can_find_an_old_skipped_translation_and_page_back(desktop, monkeypatch):
    root, overlay, panel, state = desktop
    overlay.show_recent()
    reader = panel.reader
    for i in range(1, 24):
        state.add_subtitle(_cue(i))
    state.go_live(240.)
    state.reading.advance(240.)
    overlay.set_running(True)
    root.update()
    assert state.reading.manual_skipped == 22 and state.visible_ids == (23, 23)
    assert reader.matches[0].index == 16 and reader.older.winfo_ismapped()
    reader.older.invoke()
    root.update()
    assert [e.index for e in reader.matches] == list(range(8, 16))
    state.add_subtitle(_cue(24))
    overlay.set_running(True)
    root.update()
    assert reader.matches[-1].index == 15 and reader._paused
    reader.older.invoke()
    root.update()
    assert [e.index for e in reader.matches] == list(range(1, 8))
    reader.newer.invoke()
    root.update()
    assert reader.matches[0].index == 8
    reader.query.set("вечер 2")
    root.update()
    assert reader.matches[0].index == 2 and reader.matches[-1].index == 24
    reader.query.set("晚上好")
    root.update()
    assert reader._match_count == 24 and len(reader.matches) == state.history_lines
    copied = []
    monkeypatch.setattr(reader.reader, "clipboard_clear", copied.clear)
    monkeypatch.setattr(reader.reader, "clipboard_append", copied.append)
    reader.copy.invoke()
    assert copied[0].count("Добрый вечер") == 24
    reader.older.invoke()
    assert reader.matches[-1].index == 16
    reader.latest()
    root.update()
    assert reader.matches[-1].index == 24
    state.begin_session()
    overlay.render()
    root.update()
    assert not reader.matches and not reader.older.winfo_ismapped() and not state.session_entries


@pytest.mark.parametrize("desktop", [96, 144, 192], indirect=True)
def test_caption_panel_presets_and_toolbar_at_each_language_and_scale(desktop):
    root, overlay, panel, state = desktop
    panel.select_page("Behaviour")
    root.update()
    page = panel.caption_panel
    state.set_status("Listening... Example")
    state.translation_runtime = TranslationRuntime("Vulkan0", "Example", 33, 33)
    state.add_subtitle(_cue(1))
    state.reading.advance(10.5)
    root.maxsize(panel.ui.px(1200), panel.ui.px(500))
    root.geometry(f"{panel.ui.px(1100)}x{panel.ui.px(300)}+-14000+200")
    overlay.set_running(True)
    root.update()

    def pick(name, index):
        box = page.pickers[name]
        box.current(index)
        box.event_generate("<<ComboboxSelected>>")
        root.update()

    for language in ("zh", "en", "ru"):
        state.ui_language = language
        overlay.render()
        root.update()
        pick("mode", 2)
        assert page.pickers["mode"].get() == i18n.translate("Study", language)
        assert page.variables["strict"].get() and page.switches["strict"].instate(["disabled"])
        assert state.captions.aligned and state.captions.layout == "double"
        assert page.pickers["catchup_after"].instate(["disabled"])
        assert page.switches["separate_preview"].instate(["!disabled"])
        pick("mode", 1)
        assert state.captions.mode == "reading" and not state.captions.paginated
        assert not page.variables["strict"].get() and page.switches["strict"].instate(["!disabled"])
        pick("mode", 0)
        assert page.pickers["layout"].current() == 1 and page.pickers["long_text"].current() == 1
        pick("long_text", 0)
        assert state.captions.layout == "single" and not state.captions.paginated
        pick("layout", 1)
        assert state.captions.long_text == "pages"
        pick("min_hold", 0)
        pick("catchup_after", 60)
        assert state.captions.min_hold == 1 and state.captions.catchup_after == 8
        for name in ("adaptive", "backlog_hint", "smart_segments", "pretranslate", "show_latency", "strict"):
            before = getattr(state.captions, name)
            page.switches[name].invoke()
            assert getattr(state.captions, name) is not before
            page.switches[name].invoke()
            assert getattr(state.captions, name) is before
        for widget in (*page.pickers.values(), *page.switches.values()):
            assert widget.winfo_width() >= widget.winfo_reqwidth()
        for sequence in ("<F8>", "<F9>", "<F10>", "<Control-Key-1>", "<Control-Key-2>", "<Control-Key-3>"):
            assert root.bind(sequence) and panel.window.bind(sequence)
        for sequence in ("<Control-Key-4>", "<Control-Key-5>", "<Control-Key-6>", "<Control-Tab>"):
            assert panel.window.bind(sequence)
        for button in (overlay.pause_button, overlay.runtime_button, overlay.settings_button, overlay.more_button):
            assert button.winfo_ismapped() and button.winfo_width() >= button.winfo_reqwidth()

    state.ui_language = "zh"
    state.captions = state.captions.updated("show_latency", True)
    overlay.render()
    root.update()
    assert "延迟 1.1 秒" in overlay.caption_button.cget("text")
    overlay.pause_button.invoke()
    assert state.reading.paused
    assert overlay.caption_button.cget("text") == "字幕已暂停"
    for i in range(2, 5):
        state.add_subtitle(_cue(i))
    state.display_wait = 4.2
    overlay.set_running(True)
    root.update()
    assert "落后 4.2 秒 · 3 条待显示 · 回到实时" in overlay.caption_button.cget("text")
    state.captions = state.captions.updated("backlog_hint", False)
    overlay.render()
    assert overlay.caption_button.cget("text") == "字幕已暂停"
    state.captions = state.captions.updated("backlog_hint", True)
    overlay.render()
    assert overlay.caption_button.winfo_ismapped()
    overlay.caption_button.invoke()
    assert not state.reading.paused and state.reading.jump_requested
    assert state.reading.advance(50.).index == 4
    overlay.set_running(True)
    assert not overlay.on_stop.called and not overlay.on_start.called
