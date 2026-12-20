from types import SimpleNamespace

import pytest

from live_subtitles.gui.single_line import SingleLineSubtitleView, single_line_text
from live_subtitles.gui.state import DEFAULT_OUTLINE_COLOR


class Canvas:
    def __init__(self, *args, **kwargs):
        self.options = kwargs
        self.items = {}
        self._next_id = 0
        self.bindings = {}
        self.timers = {}
        self._timer_number = 0

    def configure(self, **kwargs):
        self.options.update(kwargs)

    def pack(self, **kwargs):
        pass

    def bind(self, event, callback):
        self.bindings[event] = callback

    def create_text(self, x, y, **options):
        self._next_id += 1
        item = self._next_id
        self.items[item] = dict(options, coords=(x, y))
        return item

    def itemconfigure(self, item, **options):
        self.items[item].update(options)

    def delete(self, item):
        self.items.pop(item, None)

    def tag_lower(self, item):
        pass

    def coords(self, item, *coordinates):
        if coordinates:
            self.items[item]['coords'] = coordinates
        return self.items[item]['coords']

    def bbox(self, item):
        options = self.items[item]
        if options.get('state') == 'hidden':
            return None
        size = options['font'][1]
        width = len(options['text']) * size
        x, y = options['coords']
        # Include overhang and line spacing, like Tk's native text bbox.
        return (x - 1, y, x + width + 1, y + size * 2)

    def after(self, milliseconds, callback):
        self._timer_number += 1
        name = f'timer-{self._timer_number}'
        self.timers[name] = callback
        return name

    def after_cancel(self, name):
        self.timers.pop(name, None)

    def tick(self):
        callbacks, self.timers = self.timers, {}
        for callback in callbacks.values():
            callback()


@pytest.fixture
def view():
    now = [0.0]
    canvas_api = SimpleNamespace(Frame=Canvas, Canvas=Canvas, TclError=RuntimeError)
    result = SingleLineSubtitleView(
        None, tk_module=canvas_api, clock=lambda: now[0],
    )
    result._on_configure(SimpleNamespace(width=600, height=200))
    result._test_now = now
    return result


def render(view, ru='Привет', zh='你好', index=1, **kwargs):
    return view.render_lines(
        ru, zh, cue_ids=(index, index),
        **dict(show_russian=True, russian_font_size=20, chinese_font_size=34, **kwargs),
    )


def test_normalization_preserves_unicode_without_line_breaks():
    assert single_line_text('  Привет\r\n мир\t你好\u2028世界\u2029! ') == 'Привет мир 你好 世界 !'


def test_only_latest_caption_has_one_item_per_language_without_scrolling(view):
    display = view
    display.render_lines(
        'Новая\nстрока', '新的\r\n字幕', cue_ids=(2, 2),
        show_russian=True, russian_font_size=20, chinese_font_size=34,
    )
    items = list(display.canvas.items.values())
    assert [item['text'] for item in items] == ['Новая строка', '新的 字幕']
    assert all(item['width'] == 0 for item in items)
    assert 'yscrollcommand' not in display.canvas.options
    assert '<MouseWheel>' not in display.canvas.bindings


def test_fitting_text_stays_centered_without_animation_timer(view):
    display = view
    render(display)
    assert display.canvas.timers == {}
    for line in display._lines:
        left, _, right, _ = display.canvas.bbox(line.item)
        assert (left + right) / 2 == 300
        assert line.overflow == 0


def test_russian_preview_does_not_rewind_scrolling_translation(view):
    style = dict(show_russian=True, russian_font_size=20, chinese_font_size=34)
    chinese = "这是一条长译文" * 15
    view.render_lines("Первое", chinese, cue_ids=(3, 1), **style)
    view._test_now[0] = view.PAUSE + 2
    view.canvas.tick()
    before = view.canvas.coords(view._items[1])[0]
    assert before < 0
    view.render_lines("Первое слово", chinese, cue_ids=(3, 1), **style)
    assert view.canvas.coords(view._items[1])[0] == before
    view.render_lines("Первое слово", chinese, cue_ids=(3, 2), **style)
    assert view.canvas.coords(view._items[1])[0] > before


@pytest.mark.parametrize("show_russian", [True, False])
def test_runtime_keeps_scrolled_tail_through_previews_silence_and_stop(view, monkeypatch, show_russian):
    from live_subtitles.gui import app
    from live_subtitles.gui.controller import DemoOverlayController
    from live_subtitles.gui.events import ListeningEvent, RussianPreview, StoppedEvent, SubtitleEvent
    from live_subtitles.gui.overlay import OverlayRenderer
    from live_subtitles.gui.state import SubtitleViewState

    state = SubtitleViewState(show_russian=show_russian)
    controller = DemoOverlayController()
    root = SimpleNamespace()
    renderer = OverlayRenderer(root, status_widget=None, subtitle_view=view)
    overlay = SimpleNamespace(
        subtitle_view=view,
        set_running=lambda *args, **kwargs: renderer.render_captions(state),
    )
    monkeypatch.setattr(app, "SubtitleOverlay", lambda *args, **kwargs: overlay)
    gui = app.GuiRuntime(root, state, controller, ui_poll_ms=50, clock=lambda: view._test_now[0])

    def poll(now, *events):
        view._test_now[0] = now
        view.canvas.tick()
        for event in events:
            controller.events.put(event)
        gui._consume_events()

    first = "正在阅读课程内容" * 10
    poll(0., ListeningEvent("test", 0.), SubtitleEvent(1, "Раз.", first, 1., None, None, 0.))
    line = view._rows[1]
    poll(3., RussianPreview("Сле", 3.))
    assert 0 < line.offset < line.overflow
    poll(20.)
    assert line.offset == line.overflow and not view.chinese_finished()
    for now, text in ((21., "След"), (22., ""), (23., "Следующее"), (143., "")):
        poll(now, RussianPreview(text, now))
        assert view._rows[1] is line and line.offset == line.overflow
        assert view.chinese_finished() and not view.canvas.timers
        assert view._texts[1] == first and controller.metrics.displayed_subtitles == 1
    second = "下一句继续滚动" * 10
    poll(144., SubtitleEvent(2, "Два.", second, 1., None, None, 144.), StoppedEvent("stop", 144.))
    assert view._rows[1].offset == 0 and view._texts[1] == second
    poll(164.)
    poll(284.)
    assert view._texts == ("Два." if show_russian else "", second)
    assert view._rows[1].offset == view._rows[1].overflow > 0
    assert view.chinese_finished() and not view.canvas.timers
    assert controller.metrics.displayed_subtitles == 2


def test_chinese_overflow_reaches_final_glyph_before_replacement_and_stays_there(view):
    from live_subtitles.gui.reading import CATCHUP_RATE, reading_seconds, reading_units
    text = "教室中的数学课" * 14
    render(view, ru="", zh=text, waiting=True)
    line, = view._lines
    assert line.overflow > 0
    view._test_now[0] = reading_seconds(reading_units(text), CATCHUP_RATE) - .4
    view.canvas.tick()
    assert view.canvas.coords(line.item)[0] == pytest.approx(line.origin_x - line.overflow)
    assert not view.canvas.timers


def test_scroll_keeps_its_position_when_a_successor_arrives_and_waits_for_the_tail(view):
    text = "正在阅读课程内容" * 10
    render(view, ru="", zh=text)
    line, = view._lines
    view._test_now[0] = 4.
    view.canvas.tick()
    before = line.offset
    assert 0 < before < line.overflow / 4
    assert not render(view, ru="", zh=text, waiting=True)
    view.canvas.tick()
    assert line.offset == before
    view._test_now[0] = 5.
    view.canvas.tick()
    assert before < line.offset < line.overflow
    # Simulate Tk being blocked past the ordinary replacement time.
    view._test_now[0] = 20.
    assert not view.chinese_finished()
    view.canvas.tick()
    assert line.offset == pytest.approx(line.overflow) and not view.chinese_finished()
    view._test_now[0] += .46
    assert view.chinese_finished()
    render(view, ru="", zh=text, index=2)
    assert not view.chinese_finished() and view._lines[0].offset == 0


def test_exact_fit_is_static_but_one_pixel_overflow_moves_after_pause(view):
    display = view
    render(display, ru='Я' * 20, zh='')
    exact_width = 20 * 20 + 2 + display.PADDING * 2
    display._on_configure(SimpleNamespace(width=exact_width, height=200))
    assert display.canvas.timers == {}
    display._on_configure(SimpleNamespace(width=exact_width - 1, height=200))
    assert display._lines[0].overflow == 1
    initial = display.canvas.coords(display._items[0])
    display._test_now[0] = display.PAUSE + 0.1
    display.canvas.tick()
    assert display.canvas.coords(display._items[0])[0] == initial[0] - 1
    assert len(display.canvas.timers) == 1


def test_only_overflowing_language_moves_and_unchanged_poll_does_not_reset(view):
    display = view
    render(display, ru='Я' * 50, zh='短')
    russian, chinese = display._lines
    initial_ru = display.canvas.coords(russian.item)
    initial_zh = display.canvas.coords(chinese.item)
    assert display.canvas.bbox(russian.item)[0] == display.PADDING
    assert display.canvas.items[russian.item]['text'] == 'Я' * 50
    display._test_now[0] = display.PAUSE + 0.5
    display.canvas.tick()
    moved = display.canvas.coords(russian.item)
    assert moved[0] == initial_ru[0] - display.SPEED * 0.5
    assert not render(display, ru='Я' * 50, zh='短')
    assert display.canvas.coords(russian.item) == moved
    assert display.canvas.coords(chinese.item) == initial_zh
    assert len(display.canvas.timers) == 1


def test_new_caption_resets_animation_to_start(view):
    display = view
    render(display, ru='Я' * 50)
    display._test_now[0] = 2.0
    display.canvas.tick()
    assert render(display, ru='Н' * 60, index=2)
    assert display.canvas.bbox(display._items[0])[0] == display.PADDING
    assert display.canvas.items[display._items[0]]['text'] == 'Н' * 60
    assert len(display.canvas.timers) == 1


def test_resize_stops_animation_when_text_fits_and_restarts_on_overflow(view):
    display = view
    render(display, ru='Я' * 50)
    display._on_configure(SimpleNamespace(width=1200, height=200))
    left, _, right, _ = display.canvas.bbox(display._items[0])
    assert (left + right) / 2 == 600
    assert display.canvas.timers == {}
    display._on_configure(SimpleNamespace(width=600, height=200))
    assert display.canvas.bbox(display._items[0])[0] == display.PADDING
    initial = display.canvas.coords(display._items[0])
    assert not display._on_configure(SimpleNamespace(width=600, height=200))
    display.canvas.tick()
    assert display.canvas.coords(display._items[0]) == initial
    assert len(display.canvas.timers) == 1


def test_vertical_fit_uses_complete_glyph_bounds_and_restores_requested_sizes(view):
    display = view
    render(display)
    display._on_configure(SimpleNamespace(width=600, height=65))
    assert display.effective_russian_font_size < 20
    assert display.effective_chinese_font_size < 34
    for line in display._lines:
        _, top, _, bottom = display.canvas.bbox(line.item)
        assert 0 <= top < bottom <= 65
    assert display.canvas.options['height'] == 20 * 2 + 34 * 2 + display.GAP + display.PADDING * 2
    display._on_configure(SimpleNamespace(width=600, height=200))
    assert (display.effective_russian_font_size, display.effective_chinese_font_size) == (20, 34)


def test_short_window_keeps_both_rows_and_requests_their_full_height(view):
    display = view
    render(display)
    display._on_configure(SimpleNamespace(width=600, height=20))
    assert display.canvas.options['height'] > 20
    assert len(display._lines) == 2
    display._on_configure(SimpleNamespace(width=600, height=display.canvas.options['height']))
    assert len(display._lines) == 2
    assert all(item['state'] == 'normal' for item in display.canvas.items.values())


def test_hiding_russian_keeps_chinese_static(view):
    display = view
    render(display, ru='Я' * 50)
    two_row_height = display.canvas.options['height']
    display.render_lines(
        'Я' * 50, '短', cue_ids=(1, 1),
        show_russian=False, russian_font_size=20, chinese_font_size=34,
    )
    assert display.canvas.items[display._items[0]]['state'] == 'hidden'
    assert display.canvas.items[display._items[1]]['state'] == 'normal'
    assert len(display._lines) == 1
    assert display.canvas.options['height'] == 34 * 2 + display.PADDING * 2
    assert display.canvas.options['height'] < two_row_height


def test_clear_and_destroy_leave_no_animation(view):
    display = view
    render(display, ru='Я' * 50)
    display.render_lines('', '', cue_ids=(0, 0), show_russian=True, russian_font_size=20, chinese_font_size=34)
    assert display.canvas.timers == {}
    assert display._lines == []
    render(display, ru='Я' * 50)
    display._on_destroy(SimpleNamespace(widget=display.canvas))
    assert display.canvas.timers == {}


def test_outline_preserves_text_and_fits_complete_stroke_bounds(view):
    display = view
    render(display, text_outline=True)
    assert sum(map(len, display._outline_groups.values())) == 16
    assert all(display.canvas.items[item]['fill'] == DEFAULT_OUTLINE_COLOR for group in display._outline_groups.values() for item, _, _ in group)
    display._on_configure(SimpleNamespace(width=600, height=display.canvas.options['height']))
    for line in display._lines:
        left, top, right, bottom = display.canvas.bbox(line.item)
        assert top >= 1 and bottom + 1 <= display.canvas.options['height']
    render(display, text_outline=False)
    assert not display._outline_groups


def test_zero_text_opacity_hides_both_text_and_outline_in_fallback(view):
    display = view
    render(display, text_outline=True, text_opacity=0)
    assert not display._outline_groups
    assert all(display.canvas.items[item]['state'] == 'hidden' for item in display._items)
    render(display, text_outline=True, text_opacity=1)
    assert sum(map(len, display._outline_groups.values())) == 16
    assert all(display.canvas.items[item]['state'] == 'normal' for item in display._items)

def test_other_row_can_appear_and_disappear_without_relayout_or_scroll_restart(view, monkeypatch):
    from unittest.mock import Mock
    style = dict(show_russian=True, russian_font_size=20, chinese_font_size=34)
    chinese = "较长的字幕在俄语预览更新期间继续滚动。" * 5
    view.render_lines("", chinese, cue_ids=(0, 1), **style)
    view._test_now[0] = 3
    view.canvas.tick()
    before = view.canvas.coords(view._items[1])
    timer = view._timer
    layout = Mock(wraps=view._layout)
    monkeypatch.setattr(view, "_layout", layout)
    for index, text in enumerate(("Первое", "Первое слово", "", "Снова"), 1):
        view.render_lines(text, chinese, cue_ids=(index, 1), **style)
        assert view.canvas.coords(view._items[1]) == before
        assert view._timer == timer
    layout.assert_not_called()


def test_hidden_previews_do_not_measure_paint_or_reschedule(view, monkeypatch):
    from unittest.mock import Mock
    style = dict(show_russian=False, russian_font_size=20, chinese_font_size=34)
    chinese = "课堂中正在显示的长句" * 10
    view.render_lines("", chinese, cue_ids=(0, 1), **style)
    update = Mock(wraps=view._update_rows)
    monkeypatch.setattr(view, "_update_rows", update)
    timer = view._timer
    for index in range(1, 11):
        assert not view.render_lines(str(index), chinese, cue_ids=(index, 1), **style)
    update.assert_not_called()
    assert view._timer == timer


def test_static_pages_hold_their_position_across_preview_changes_pause_and_resize(view):
    from live_subtitles.caption_options import CaptionOptions

    options = CaptionOptions()
    text = "今天我们讨论线性算子，以及它们在希尔伯特空间中的应用。" * 4
    render(view, zh=text, options=options, text_outline=True)
    assert len(view.page_lines) == 2 and view.has_next_page
    assert all(row.offset == row.overflow == 0 for row in view._lines)
    assert not view.canvas.timers
    view.next_page()
    anchor = view._anchor
    current = view.page_lines
    render(view, ru="Другой текст", zh=text, options=options, text_outline=True)
    assert view.page_lines == current and view.page_index == 1
    render(view, ru="Другой текст", zh=text, options=options, paused=True, text_outline=True)
    view.next_page()
    assert view.page_lines == current and view.page_index == 1
    view._on_configure(SimpleNamespace(width=390, height=220))
    page = view._pages[view.page_index]
    assert page.start <= anchor < page.end
    assert all(row.overflow == 0 for row in view._lines)
    view._test_now[0] = 60.
    render(view, zh=text, options=options, text_outline=True)
    assert view.page_text == page.text
    render(view, index=2, zh="明白了。", options=options)
    assert view.page_lines == ("明白了。",)
    assert view._rows[2] is None and view.page_index == 0 and not view.has_next_page
    render(view, index=3, zh=text, options=options.updated("layout", "single"))
    assert len(view.page_lines) == 1 and view.has_next_page
    view.next_page()
    assert view.page_index == 1 and len(view.page_lines) == 1
    render(view, index=4, zh=text, options=options.for_mode("reading"))
    assert not view.page_count and not view.has_next_page
    assert view._rows[1].overflow > 0 and view._rows[2] is None


def test_f9_freezes_both_scroll_positions_and_tail_dwell(view):
    text, russian = "超出画面宽度的长句" * 10, "Очень длинная фраза " * 8
    render(view, ru=russian, zh=text)
    view._test_now[0] = 2.5
    view.canvas.tick()
    render(view, ru=russian, zh=text, paused=True)
    frozen = [row.offset for row in view._lines]
    assert not view.canvas.timers and all(value > 0 for value in frozen)
    view._test_now[0] += 100.
    view.canvas.tick()
    assert [row.offset for row in view._lines] == frozen
    render(view, ru=russian, zh=text, paused=False)
    assert [row.offset for row in view._lines] == pytest.approx(frozen)
    view._test_now[0] += .1
    view.canvas.tick()
    assert view._rows[1].offset > frozen[1]
    view._test_now[0] += 15.
    view.canvas.tick()
    render(view, ru=russian, zh=text, paused=True)
    view._test_now[0] += 50.
    assert not view.chinese_finished()
    render(view, ru=russian, zh=text, paused=False)
    assert not view.chinese_finished()
    view._test_now[0] += .5
    assert view.chinese_finished()


def test_study_alignment_is_visible_and_live_source_is_a_different_smaller_row(view):
    from live_subtitles.caption_options import CaptionOptions
    from live_subtitles.gui.overlay import OverlayRenderer
    from live_subtitles.gui.state import SubtitleEntry, SubtitleViewState

    state = SubtitleViewState(show_russian=False, captions=CaptionOptions().for_mode("study"))
    state.ui_language = "zh"
    state.add_subtitle(SubtitleEntry(1, "Первая.", "这是第一句。", 0., .3, .5))
    state.reading.advance(0.)
    state.preview = "Вторая"
    renderer = OverlayRenderer(SimpleNamespace(), status_widget=None, subtitle_view=view)
    renderer.render_captions(state)
    assert view._texts == ("Первая.", "这是第一句。") and view._cue_ids == (1, 1)
    assert view._rows[3] is None
    state.captions = state.captions.updated("separate_preview", True)
    renderer.render_captions(state)
    assert view._visible[3] == "正在识别 · Вторая"
    assert view._tops[3] < view._tops[0]
    assert view.canvas.items[view._rows[3].item]["font"][1] < view.effective_russian_font_size
    assert view._text_colors[3] != view._text_colors[0]
    state.pause_display(True, 1.)
    state.confirm_source(2, "Вторая.")
    renderer.render_captions(state)
    assert view._visible[3] == "正在识别 · Вторая"
    state.pause_display(False, 2.)
    state.show_russian = True
    state.captions = state.captions.for_mode("live")
    renderer.render_captions(state)
    assert view._texts[0] == "正在翻译 · Вторая." and view._rows[3] is None
    assert view._cue_ids == (2, 1)
    state.captions = state.captions.updated("preview_label", False)
    renderer.render_captions(state)
    assert view._texts[0] == "Вторая."
    state.captions = state.captions.updated("strict", True)
    renderer.render_captions(state)
    assert view._cue_ids == (1, 1) and view._visible[3] == "Вторая."


def test_runtime_drains_pages_after_stop_without_rewriting_srt(view, monkeypatch):
    from live_subtitles.caption_options import CaptionOptions
    from live_subtitles.gui import app
    from live_subtitles.gui.controller import DemoOverlayController
    from live_subtitles.gui.events import StoppedEvent, SubtitleEvent
    from live_subtitles.gui.overlay import OverlayRenderer
    from live_subtitles.gui.state import SubtitleViewState
    from unittest.mock import Mock

    state = SubtitleViewState(captions=CaptionOptions().for_mode("study"))
    controller = DemoOverlayController()
    root = SimpleNamespace()
    renderer = OverlayRenderer(root, status_widget=None, subtitle_view=view)
    overlay = SimpleNamespace(subtitle_view=view, set_running=lambda *a, **kw: renderer.render_captions(state))
    monkeypatch.setattr(app, "SubtitleOverlay", lambda *a, **kw: overlay)
    gui = app.GuiRuntime(root, state, controller, ui_poll_ms=50, clock=lambda: view._test_now[0])
    gui.archive = Mock()
    text = "首先讨论这个定义，然后再来证明。" * 6
    controller.events.put(SubtitleEvent(1, "Раз.", text, 1., .1, .2, 0., 0., 1.))
    controller.events.put(StoppedEvent("done", 1.))
    gui._consume_events()
    assert view.page_count >= 3 and state.visible_ids == (1, 1)
    shown = [view.page_text]
    state.pause_display(True, 1.)
    view._test_now[0] = 16.
    gui._consume_events()
    assert view.page_text == shown[0]
    state.pause_display(False, 16.)
    gui._consume_events()
    assert view.page_text == shown[0] and view.page_index == 0
    for i in range(1, view.page_count):
        view._test_now[0] += 8.
        gui._consume_events()
        assert view.page_index == i
        assert state.visible_ids == view._cue_ids == (1, 1)
        shown.append(view.page_text)
    assert "".join(shown) == text
    assert controller.metrics.page_turns == view.page_count - 1
    assert controller.metrics.displayed_subtitles == 1 and state.reading.first_shown_at == 0.
    gui.archive.save.assert_called_once_with(1, 0., 1., "Раз.", text)
