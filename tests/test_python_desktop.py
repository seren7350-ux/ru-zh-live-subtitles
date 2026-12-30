"""Exercise the Python D2D renderer without creating any visible HWND."""
from __future__ import annotations

from concurrent.futures import Future
import ctypes as ct
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

if sys.platform != "win32":
    pytest.skip("DirectWrite and Direct2D require Windows", allow_module_level=True)

from live_subtitles.audio.recording import AudioDevice
from live_subtitles.diagnostic_export import ExportResult
from live_subtitles.gui import desktop
from live_subtitles.gui.app import GuiRuntime
from live_subtitles.gui.controller import DemoOverlayController
from live_subtitles.gui.desktop_caption import DesktopCaption
from live_subtitles.gui.desktop_geometry import (
    BOTTOM, BOTTOM_LEFT, BOTTOM_RIGHT, LEFT, MOVE, RIGHT, TOP, TOP_LEFT, TOP_RIGHT, Drag, Screen,
)
from live_subtitles.gui.desktop_view import PAGES, View
from live_subtitles.gui.direct2d import Font, Graphics, Rect, Surface
from live_subtitles.gui.directwrite import han_ranges, trace
from live_subtitles.gui.microphone_selector import MicrophoneSelectorModel
from live_subtitles.gui.state import SubtitleEntry, SubtitleViewState
from live_subtitles.preferences import Preferences, validated


@pytest.fixture()
def graphics():
    graphics = Graphics()
    try:
        yield graphics
    finally:
        graphics.close()


def test_shaped_outline_respects_opacity_and_cache_limit(graphics):
    spans = list(han_ranges("A😀中文 USB，俄"))
    assert [(r.start, r.length) for r in spans] == [(3, 2), (9, 2)]
    surface = Surface(graphics, 720, 100, layered=True)
    try:
        font = Font(36, 600, True)
        sample = "俄中字幕 · Пример"
        line = surface.shape(sample, font)
        assert line.width > 0 and line.height > 0
        outline = trace(graphics.factory, line)
        assert outline is not None and trace(graphics.factory, line) is outline
        with surface.frame(0, 1 / 255):
            surface.caption(10, 50, sample, font, 0xffffff, .6, 0xff0000)
        data = ct.string_at(surface.bits, 720 * 100 * 4)
        assert min(data[3::4]) == 1 and 151 <= max(data[3::4]) <= 154
        assert max(r - b for r, b in zip(data[2::4], data[0::4])) > 10
        for i in range(220):
            surface.measure(f"Текст {i}", font)
        assert len(surface._lines) <= 64
    finally:
        surface.close()


@pytest.mark.parametrize("dpi", [96, 144, 192])
def test_drag_targets_and_opposite_edges_stay_fixed(dpi):
    work = Screen((-1920, 0, 1920, 1040), dpi)
    area = (-1500, 200, 900, 180)
    assert work.hit(area, (-1501, 250)) == 0
    for i, y in enumerate((201, 272, 378)):
        for j, x in enumerate((-1498, -1110, -602)):
            hit = work.hit(area, (x, y))
            assert hit == ((TOP_LEFT, TOP, TOP_RIGHT), (LEFT, MOVE, RIGHT),
                           (BOTTOM_LEFT, BOTTOM, BOTTOM_RIGHT))[i][j]
            drag = Drag(area, hit, (x, y), work, True, False)
            xx, yy, width, height = drag.geometry((x + 12, y - 6), 80)
            assert xx == area[0] + 12 * (not j or hit == MOVE)
            assert yy == area[1] - 6 * (not i or hit == MOVE)
            assert width == area[2] + (j - 1) * 12
            assert height == area[3] - (i - 1) * 6
            if hit == LEFT:
                assert drag.geometry((x + 1200, y), 80) == (-1120, 200, 520, 180)
    assert work.main(area, (4000, 3000, 960, 620))[0] < 0


def test_legacy_window_state_and_new_coordinates_are_independent():
    ok = {"window_rect": [-1410, 780, 900, 0], "main_rect": [50, 40, 974, 730]}
    assert validated(ok) == ok
    assert validated({"main_rect": [90, 50, 900, 0]}) == {}
    assert validated({"main_rect": [20, 30, 801, 550], "window_rect": [True, 3, 1000, 8]}) == {
        "main_rect": [20, 30, 801, 550]}


def test_empty_caption_survives_clear_and_waiting_is_presentation_only(graphics):
    s = SubtitleViewState(opacity=0, text_outline=True)
    s.ui_language = "zh"
    space = Screen((0, 0, 1600, 900))
    cap = DesktopCaption(graphics, space, s, None)
    try:
        assert cap.waiting == "等待语音输入…" and cap.visible and cap.paint()
        assert not cap.paint() and not cap.page_text and not s.chinese_line and not cap.rendered_ids[1]
        s.ui_language = "ru"
        cap.render()
        assert cap.waiting == "Ожидание речи…" and cap.paint()
        cap.hidden = True
        assert not cap.paint() and not cap.visible
        s.reading.current = SubtitleEntry(1, "Язык", "中文字幕与分页测试。" * 28, 1., None, None)
        cap.render()
        assert cap.page_count > 1 and not cap.waiting and not cap.paint()
        cap.hidden = False
        first = cap.page_text
        assert cap.paint() and not cap.chinese_overflow
        cap.next_page()
        start = cap._anchor
        cap.place(space, (23, 45, 810, 121), False)
        page = cap._pages[cap.page_index]
        assert start == len(first) and page.start <= start < page.end
        assert cap.paint() and not cap.chinese_overflow
        s.clear()
        cap.render()
        assert cap.visible and cap.waiting and cap.page_text == ""
        s.opacity = .5
        cap.render()
        assert cap.visible and not cap.waiting and cap.paint()
        s.text_opacity = s.opacity = 0
        cap.render()
        assert not cap.visible
        cap.reset(space)
        assert cap.preference[3] == 0
    finally:
        cap.close()


@pytest.fixture()
def panel(monkeypatch, tmp_path):
    api = Mock()
    api.GetDpiForWindow.return_value = 96
    api.MonitorFromWindow.return_value = 0
    api.IsIconic.return_value = api.IsZoomed.return_value = False
    api.MessageBoxW.return_value = 6
    api.GetKeyState.return_value = 0
    monkeypatch.setattr(desktop, "user", api)
    monkeypatch.setattr(desktop, "bounds", lambda _, client=False: (10, 20, 944, 704))
    monkeypatch.setattr(desktop, "release", Mock())
    monkeypatch.setattr(desktop, "pressed", lambda: False)
    monkeypatch.setattr(desktop, "cursor", Mock())
    monkeypatch.setattr(Screen, "at", staticmethod(lambda rect: Screen((0, 0, 1920, 1040))))
    monkeypatch.setattr(Surface, "publish", Mock())
    host = SimpleNamespace(main=1, caption=2, open=Mock(), visible=True, finished=False,
                           choose_color=Mock(return_value="#cbaefa"), reveal=Mock(), after=Mock())
    controller = DemoOverlayController()
    controller.set_device_index = Mock(return_value=True)
    state = SubtitleViewState(auto_start=False, topmost=False, toolbar_visible=True)
    mic = MicrophoneSelectorModel(enumerate_devices=lambda: [
        AudioDevice(10, "USB", 1, 16000, True, host_api="Windows WASAPI")])
    models = Mock()
    models.snapshot.return_value = models.refresh.return_value = SimpleNamespace(ready=True)
    ui = GuiRuntime(host, state, controller, desktop=True, ui_poll_ms=20, microphone_selector=mic,
                    model_assets=models, srt_directory=tmp_path / "srt", preferences=Preferences(tmp_path / "p.json"),
                    saved_preferences={"window_rect": [23, 13, 911, 280]})
    try:
        yield ui.overlay
    finally:
        ui.overlay.dispose()


@pytest.mark.parametrize("language", ["zh", "en", "ru"])
def test_localized_controls_fit_and_retired_actions_are_absent(panel, language):
    panel.act("lang:" + language)
    panel.act("show_russian")
    panel.act("text_outline")
    for dpi in (96, 144, 192):
        scale = dpi / 96
        for width, height in ((660, 438), (770, 501), (840, 650), (880, 500), (944, 704)):
            target = Surface(panel.graphics, round(width * scale), round(height * scale), scale=scale)
            try:
                for page in PAGES:
                    panel.change_page(page)
                    panel.runtime.srt_directory = "SRT"
                    view = View(panel, target)
                    view.render()
                    assert not target.trimmed, (page, dpi, width, target.trimmed)
                    actions = {h.action for h in view.hits}
                    assert {"clear", "hide", "start", *PAGES} <= actions
                    assert not actions.intersection({"border", "position", "topmost", "toolbar", "lock", "preview"})
                    assert all(0 <= h.area.x and h.area.right <= width and h.area.h > 0 for h in view.hits)
                with target.frame(0):
                    target.label(Rect(0, 0, 80, 25), "Очень длинное имя микрофона", Font(16), 0xffffff)
                assert target.trimmed
            finally:
                target.close()


def test_style_reset_restores_caption_without_changing_engine_or_main(panel):
    c, p = panel.subtitle_view, panel.state
    assert c.auto_height
    main = panel.main_rect
    c.place(c.screen, (42, 58, 610, 320), False)
    for action in ("hide", "lang:zh", "show_russian", "text_outline", "auto_outline_color",
                   "color:2", "layout", "smart_segments", "mode:cpu"):
        panel.act(action)
    assert not c.visible and p.text_color == "#ffdf75" and p.captions.layout == "single"
    assert not p.captions.smart_segments and p.translation_mode == "cpu"
    desktop.user.MessageBoxW.return_value = 7
    panel.act("reset")
    assert c.hidden and c.area[:2] == (42, 58)
    desktop.user.MessageBoxW.return_value = 6
    panel.act("reset")
    assert not c.hidden and c.preference[3] == 0
    assert c.area == c.screen.caption(p)
    assert not p.show_russian and p.captions.layout == "double" and p.text_color is None
    assert not p.captions.smart_segments and p.translation_mode == "cpu"
    assert p.ui_language == "zh" and panel.main_rect == main
    desktop.user.IsIconic.return_value = True
    c.place(c.screen, (40, 65, 750, 180), False)
    panel.runtime.save_preferences()
    saved = panel.runtime.preferences.load()
    assert saved["window_rect"] == [40, 65, 750, 180]
    assert saved["main_rect"] == list(main)
    assert {"topmost", "borderless", "toolbar_visible"}.isdisjoint(saved)


def test_controls_drive_only_their_own_session_options(panel):
    p, runtime = panel.state, panel.runtime
    panel.act("mic")
    panel.act("refresh")
    panel.act("mic:1")
    assert panel.inputs.selected_index == 10
    panel.act("auto_start")
    panel.act("engine")
    panel.act("smart_segments")
    panel.act("pretranslate")
    panel.act("mode:cpu")
    panel.set_running(True)
    panel.act("mode:auto")
    panel.act("reset")
    assert p.translation_mode == "cpu" and not p.captions.pretranslate
    assert not any(h.action.startswith("mode:") for h in panel.hits)
    panel.set_running(False)
    panel.act("reset")
    assert p.translation_mode == "auto" and p.captions.smart_segments and p.captions.pretranslate
    assert panel.inputs.selected_index == 10 and p.auto_start
    panel.act("mic")
    panel.act("reset")
    assert panel.inputs.selected_index is None
    panel.act("files")
    runtime.open_subtitles_folder = Mock()
    runtime.open_model_instructions = Mock()
    runtime.open_model_folder = Mock()
    runtime._open_path = Mock()
    runtime.recheck_model_assets = Mock()
    for action in ("open_srt", "open_models", "open_logs", "help", "verify"):
        panel.act(action)
    for method in (runtime.open_subtitles_folder, runtime.open_model_instructions, runtime.open_model_folder,
                   runtime._open_path, runtime.recheck_model_assets):
        method.assert_called_once()
    future = Future()
    runtime.export_logs = Mock(return_value=future)
    panel.act("export")
    panel.act("export")
    runtime.export_logs.assert_called_once()
    future.set_result(ExportResult(runtime.srt_directory, True, False))
    panel.render()
    assert panel.exporting is None and panel.notice and not panel.warning
    panel.reveal()
    runtime.root.reveal.assert_called_once()


def test_keyboard_focus_mouse_and_native_shortcuts(panel):
    panel.key(9, True, False)
    assert panel.page == "mic"
    panel.key(9, True, True)
    panel.key(191, True, False)
    assert panel.page == "keys"
    panel.key(188, True, False)
    assert panel.page == "style"
    panel.key(9, False, True)
    assert panel.focus == "start"
    panel.key(9, False, False)
    assert panel.focus == "style"
    panel.key(72, True, False)
    assert panel.subtitle_view.hidden
    panel.runtime.clear = Mock()
    panel.key(76, True, False)
    panel.runtime.clear.assert_called_once()
    p = panel.state
    panel.act("height")
    assert not panel.subtitle_view.auto_height
    panel.act("text_color")
    assert p.text_color == "#cbaefa"
    item = next(hit for hit in panel.hits if hit.action == "show_russian")
    point = round(item.area.cx) | round(item.area.cy) << 16
    for msg in (0x200, 0x201, 0x202):
        panel.main_message(msg, 0, point)
    assert p.show_russian
    for action, key, expected in (("chinese_font_size", 37, 71), ("russian_font_size", 40, 47),
                                  ("opacity", 37, .99), ("text_opacity", 40, .99)):
        item = next(h for h in panel.hits if h.action == action)
        panel._adjust(item, item.track.right, 0)
        panel.focus = action
        panel.key(key, False, False)
        assert getattr(p, action) == expected
    panel.runtime.start, panel.runtime.stop, panel.runtime.close = Mock(), Mock(), Mock()
    panel.key(0x77, False, False)
    panel.runtime.start.assert_called_once()
    panel.set_running(True)
    panel.key(32, True, False)
    panel.runtime.stop.assert_called_once()
    panel.key(27, False, False)
    desktop.user.ShowWindow.assert_any_call(1, 6)
    panel.key(81, True, False)
    panel.runtime.close.assert_called_once()


def test_one_lost_render_target_does_not_stop_the_worker(panel, monkeypatch):
    panel.runtime.stop = Mock()
    panel.set_running(True)
    view = panel.subtitle_view
    previous = view.surface
    publish = Mock(side_effect=[OSError("lost DC"), None])
    monkeypatch.setattr(Surface, "publish", publish)
    panel.act("show_russian")
    assert publish.call_count == 2 and view.surface is not previous
    assert panel.running and view.visible
    panel.runtime.stop.assert_not_called()
