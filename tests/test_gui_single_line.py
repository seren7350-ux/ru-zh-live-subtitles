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
        **(dict(show_russian=True, russian_font_size=20, chinese_font_size=34) | kwargs),
    )


def test_normalization_preserves_unicode_without_line_breaks():
    assert single_line_text('  Привет\r\n мир\t你好\u2028世界\u2029! ') == 'Привет мир 你好 世界 !'


@pytest.mark.parametrize("show_russian", [True, False])
def test_streaming_line_keeps_its_origin_until_width_requires_reflow(view, show_russian):
    view._on_configure(SimpleNamespace(width=1200, height=200))
    part = "第一组已经完成，"
    render(view, zh=part, leading_words=8, show_russian=show_russian)
    x = view._rows[1].origin_x
    text = part + "我们来检查结果。"
    render(view, zh=text, show_russian=show_russian)
    assert view._rows[1].origin_x == x and not view.chinese_overflow
    assert not view._rows[1].offset
    # An unexpectedly long continuation can use the reserved margin.
    render(view, zh=text + "请再检查一下剩余的几个结果。", show_russian=show_russian)
    assert view._rows[1].origin_x <= x and not view.chinese_overflow
    render(view, zh=text, index=2, show_russian=show_russian)
    assert view._rows[1].origin_x > x and not view._reserved_units


@pytest.mark.parametrize("show_russian", [True, False])
@pytest.mark.parametrize("suffix", ["请核对。", "接下来我们把两组数值放在一起比较，最后核对它们的差值。"])
def test_expected_wrap_reserves_both_axes_without_changing_page_contents(view, show_russian, suffix):
    view._on_configure(SimpleNamespace(width=1000, height=250))
    start = "这组数值已保存，"
    render(view, zh=start, leading_words=18, show_russian=show_russian)
    origin = view._rows[1]
    assert view.page_text == start and view._rows[2] is None
    render(view, zh=start + suffix, show_russian=show_russian)
    assert view.page_text == start + suffix and not view.chinese_overflow
    assert len(view.page_lines) == (2 if len(suffix) > 10 else 1)
    assert view._rows[1].origin_x == origin.origin_x and view._rows[1].origin_y == origin.origin_y
    render(view, zh="继续。", index=2, show_russian=show_russian)
    assert view._rows[1].origin_y > origin.origin_y


def test_measuring_candidate_does_not_change_a_painted_caption(view):
    render(view, zh="刚刚显示的完整字幕")
    original = view.canvas.items[view._items[1]].copy()
    for _ in range(3):
        assert not view.fits_clause("这段文字太长，不应提前显示，", 9)
        assert view.fits_clause("短语，", 9)
    assert view.canvas.items[view._items[1]] == original
    assert view.canvas.items[view._ruler]["state"] == "hidden"


@pytest.mark.parametrize("outline", [True, False])
def test_unexpected_expansion_uses_spare_line_without_moving_the_clause(view, outline):
    view._on_configure(SimpleNamespace(width=1200, height=230))
    prefix = "第一步已经完成，"
    tail = "第二步需要我们再次确认所有计算结果是否正确。"
    render(view, zh=prefix, leading_words=6, text_outline=outline)
    first = view._rows[1]
    assert view._rows[2] is None
    render(view, zh=prefix + tail, text_outline=outline)
    assert view.page_count == 1 and view.page_text == prefix + tail
    assert view.page_lines == (prefix, tail)
    assert view._rows[1] == first and not view.chinese_overflow
    assert not view.has_next_page and not any(line.offset for line in view._lines)
    render(view, zh="另外一组样本，", index=2, leading_words=10, text_outline=outline)
    render(view, zh=prefix + tail, text_outline=outline)
    assert view._rows[1] == first and view.page_lines == (prefix, tail)
    render(view, zh=prefix + tail, index=3, text_outline=outline)
    assert view.page_lines == (prefix + tail,) and not view._clause_end


def test_anchor_never_takes_space_from_a_later_page(view):
    view._on_configure(SimpleNamespace(width=1190, height=200))
    begin = "第一步已经完成，"
    whole = begin + "第二步请核对全部文件，第三步检查所有输出。" * 9
    render(view, zh=whole)
    reference = [(page.start, page.end, page.text) for page in view._pages]
    assert len(reference) > 1
    render(view, zh=begin, leading_words=6, index=2)
    render(view, zh=whole, index=2)
    assert [(page.start, page.end, page.text) for page in view._pages] == reference
    while view.has_next_page:
        assert not view.chinese_overflow
        view.next_page()
    assert not view.chinese_overflow


def test_single_line_keeps_the_admission_budget_available_after_a_short_prefix(view):
    from live_subtitles.caption_options import CaptionOptions

    options = CaptionOptions(layout="single")
    view._on_configure(SimpleNamespace(width=1500, height=220))
    render(view, zh="第一组。", options=options)
    start = "目前有三种方法，"
    assert view.fits_clause(start, 5)
    render(view, zh=start, index=2, leading_words=5, options=options)
    first = view._rows[1]
    full = start + "我们可以按照任务的具体情况选择最合适的一种方案。"
    assert .7 < view._caption_width(full) / (1500 - 2 * view.PADDING) <= .8
    render(view, zh=full, index=2, options=options)
    assert view._rows[1] == first
    assert view.page_lines == (full,) and not view.chinese_overflow
    assert not view.canvas.items[view._ruler]["text"]


def test_only_latest_caption_has_one_item_per_language_without_scrolling(view):
    display = view
    display.render_lines(
        'Новая\nстрока', '新的\r\n字幕', cue_ids=(2, 2),
        show_russian=True, russian_font_size=20, chinese_font_size=34,
    )
    items = [item for item in display.canvas.items.values() if item.get("state") != "hidden"]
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


def test_source_updates_do_not_rewind_static_pages(view):
    style = dict(show_russian=True, russian_font_size=20, chinese_font_size=34)
    chinese = "这是一条长译文" * 15
    view.render_lines("Первое", chinese, cue_ids=(3, 1), **style)
    view._test_now[0] = view.PAUSE + 2
    view.canvas.tick()
    view.next_page()
    before = view.page_text
    assert view.page_index == 1
    view.render_lines("Первое слово", chinese, cue_ids=(3, 1), **style)
    assert view.page_text == before and view.page_index == 1
    view.render_lines("Первое слово", chinese, cue_ids=(3, 2), **style)
    assert view.page_index == 0 and not view.canvas.timers


@pytest.mark.parametrize("show_russian", [True, False])
def test_runtime_keeps_last_page_through_previews_silence_and_stop(view, monkeypatch, show_russian):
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
    shown = [view.page_text]
    for index in range(1, view.page_count):
        poll(index * 8., RussianPreview("Сле", index * 8.))
        assert view.page_index == index and not view.chinese_overflow
        shown.append(view.page_text)
    assert "".join(shown) == first
    line = view._rows[1]
    for now, text in ((61., "След"), (62., ""), (63., "Следующее"), (143., "")):
        poll(now, RussianPreview(text, now))
        assert view._rows[1] is line and line.offset == line.overflow == 0
        assert not view.has_next_page and not view.canvas.timers
        assert view._texts == ("Раз." if show_russian else "", first)
        assert controller.metrics.displayed_subtitles == 1
    second = "下一句仍然完整显示" * 10
    poll(144., SubtitleEvent(2, "Два.", second, 1., None, None, 144.), StoppedEvent("stop", 144.))
    assert view.page_index == 0 and view._texts[1] == second
    for index in range(1, view.page_count):
        poll(144. + index * 8.)
    poll(284.)
    assert view._texts == ("Два." if show_russian else "", second)
    assert view._rows[1].offset == view._rows[1].overflow == 0
    assert not view.has_next_page and not view.canvas.timers
    assert controller.metrics.displayed_subtitles == 2


@pytest.mark.parametrize("layout,rows", [("single", 1), ("double", 2)])
def test_every_chinese_glyph_is_visible_once_and_the_last_stays(view, layout, rows):
    from live_subtitles.caption_options import CaptionOptions
    text = "先使用 LEFT JOIN 查询数据，然后检查 COUNT(*) 和空值。" * 7
    render(view, zh=text, options=CaptionOptions(layout))
    shown = []
    assert view.page_count > 1
    for index in range(view.page_count):
        assert view.page_index == index and 1 <= len(view.page_lines) <= rows
        assert not view.chinese_overflow and not view.canvas.timers
        assert all(view.canvas.items[view._items[i]]["state"] == "normal"
                   for i in range(1, len(view.page_lines) + 1))
        shown.append("".join(view.page_lines))
        view.next_page()
    assert "".join(shown) == text
    assert view.page_text == shown[-1] and not view.has_next_page


def test_one_pixel_chinese_overflow_creates_a_page_instead_of_clipping(view):
    from live_subtitles.caption_options import CaptionOptions
    render(view, ru="", zh="测试" * 8, options=CaptionOptions("single"))
    width = 16 * 34 + 2 + view.PADDING * 2
    view._on_configure(SimpleNamespace(width=width, height=200))
    assert view.page_count == 1 and not view.chinese_overflow
    view._on_configure(SimpleNamespace(width=width - 1, height=200))
    assert view.page_count == 2 and not view.chinese_overflow and not view.canvas.timers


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
    from live_subtitles.caption_options import CaptionOptions
    render(display, options=CaptionOptions("single"))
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
    assert all(display.canvas.items[line.item]['state'] == 'normal' for line in display._lines)
    assert display.canvas.items[display._items[2]]['state'] == 'hidden'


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
    assert display.canvas.options['height'] == 34 * 4 + display.GAP + display.PADDING * 2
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
    assert all(display.canvas.items[line.item]['state'] == 'normal' for line in display._lines)

def test_other_row_can_appear_and_disappear_without_relayout_or_page_restart(view, monkeypatch):
    from unittest.mock import Mock
    style = dict(show_russian=True, russian_font_size=20, chinese_font_size=34)
    chinese = "较长的字幕在俄语预览更新期间保持不动。" * 5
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


def test_static_pages_hold_their_position_across_source_changes_and_resize(view):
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
    render(view, index=3, zh=text, options=CaptionOptions("single"))
    assert len(view.page_lines) == 1 and view.has_next_page
    view.next_page()
    assert view.page_index == 1 and len(view.page_lines) == 1
    anchor = view._anchor
    render(view, index=3, zh=text, options=options)
    page = view._pages[view.page_index]
    assert page.start <= anchor < page.end and not view.chinese_overflow


def test_one_source_slot_is_optional_and_always_matches_the_painted_page(view):
    from live_subtitles.gui.overlay import OverlayRenderer
    from live_subtitles.gui.state import SubtitleEntry, SubtitleViewState

    state = SubtitleViewState()
    state.ui_language = "zh"
    state.add_subtitle(SubtitleEntry(1, "Первая.", "这是第一句。", 0., .3, .5))
    state.reading.advance(0.)
    state.preview = "Вторая"
    renderer = OverlayRenderer(SimpleNamespace(), status_widget=None, subtitle_view=view)
    renderer.render_captions(state)
    assert view._texts == ("", "这是第一句。") and view.rendered_ids == (0, 1)
    state.show_russian = True
    renderer.render_captions(state)
    assert view._texts == ("Первая.", "这是第一句。") and view.rendered_ids == (1, 1)
    assert len(view._lines) == 2 and len(view._rows) == 3
    state.confirm_source(2, "Вторая.")
    renderer.render_captions(state)
    assert view._texts == ("Первая.", "这是第一句。")
    state.add_subtitle(SubtitleEntry(2, "Вторая.", "第二句。", 1., .3, .5))
    state.reading.advance(3.)
    renderer.render_captions(state)
    assert view._texts == ("Вторая.", "第二句。") and view.rendered_ids == (2, 2)
    state.show_russian = False
    renderer.render_captions(state)
    assert view._texts == ("", "第二句。") and view.rendered_ids == (0, 2)


@pytest.mark.parametrize("next_ready", [False, True])
def test_failed_clause_cannot_replay_or_recharge_a_finished_page(view, monkeypatch, next_ready):
    from unittest.mock import Mock
    from live_subtitles.gui import app
    from live_subtitles.gui.controller import DemoOverlayController
    from live_subtitles.gui.events import ChineseClause, ListeningEvent, RussianConfirmed, SegmentErrorEvent, SubtitleEvent
    from live_subtitles.gui.overlay import OverlayRenderer
    from live_subtitles.gui.state import SubtitleViewState

    view._on_configure(SimpleNamespace(width=880, height=220))
    state = SubtitleViewState()
    controller = DemoOverlayController()
    root = SimpleNamespace()
    renderer = OverlayRenderer(root, status_widget=None, subtitle_view=view)
    overlay = SimpleNamespace(subtitle_view=view, set_running=lambda *a, **kw: renderer.render_captions(state))
    monkeypatch.setattr(app, "SubtitleOverlay", lambda *a, **kw: overlay)
    gui = app.GuiRuntime(root, state, controller, ui_poll_ms=50, clock=lambda: view._test_now[0])
    gui.archive = Mock()

    def poll(now, *events):
        view._test_now[0] = now
        for event in events:
            controller.events.put(event)
        gui._consume_events()

    text = "先记录每次操作的耗时，再比较它们的变化。" * 4 + "最后一页。"
    poll(0., ListeningEvent("test", 0.), SubtitleEvent(1, "Сравним.", text, 1., None, None, 0.))
    assert view.page_count > 1
    for i in range(1, view.page_count):
        poll(i * 8.)
    last, started = view.page_text, state.reading.started
    turns = controller.metrics.page_turns
    now = started + 8.
    poll(now, RussianConfirmed(2, "Вот пример.", 1., 2., now), ChineseClause(2, "这是下一个例子，", now))
    assert view.rendered_ids[1] == 2 and view.page_text == "这是下一个例子，"
    failure = SegmentErrorEvent(2, "translation", "unavailable", now + 1.)
    third = SubtitleEvent(3, "Дальше.", "请看下一页。", 1., None, None, now + 1.)
    if next_ready:
        poll(now + 1., failure, third)
    else:
        poll(now + 1., failure)
        assert view.page_text == last and not view.has_next_page
        assert state.reading.started == started
        poll(now + 1.1, third)
    assert view.rendered_ids[1] == 3 and view.page_text == third.chinese_text
    assert controller.metrics.displayed_subtitles == 2 and controller.metrics.page_turns == turns


def test_runtime_drains_pages_after_stop_without_rewriting_srt(view, monkeypatch):
    from live_subtitles.caption_options import CaptionOptions
    from live_subtitles.gui import app
    from live_subtitles.gui.controller import DemoOverlayController
    from live_subtitles.gui.events import StoppedEvent, SubtitleEvent
    from live_subtitles.gui.overlay import OverlayRenderer
    from live_subtitles.gui.state import SubtitleViewState
    from unittest.mock import Mock

    state = SubtitleViewState(show_russian=True, captions=CaptionOptions())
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
    view._test_now[0] = 1.49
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
    assert controller.metrics.displayed_subtitles == 1 and state.reading.started == view._test_now[0]
    gui.archive.save.assert_called_once_with(1, 0., 1., "Раз.", text)


OPENING = "先把第一组测量结果记在黑板上，"
COMPLETE = OPENING + "然后用第二组数据检验我们的结论。"


@pytest.mark.parametrize("layout,width", [("double", 710), ("double", 1800), ("single", 1800)])
@pytest.mark.parametrize("russian", [True, False])
def test_in_place_addition_keeps_each_painted_row_at_its_final_position(view, layout, width, russian):
    from live_subtitles.caption_options import CaptionOptions

    view._on_configure(SimpleNamespace(width=width, height=270))
    style = dict(options=CaptionOptions(layout), show_russian=russian, target_units=14., text_outline=True)
    render(view, zh=COMPLETE, **style)
    assert view.page_count == 1 and view.growing and view.page_text == OPENING
    assert not view.fits_clause("还有一组数据，", 3)
    rows = [(i, row.origin_x, row.origin_y) for i, row in enumerate(view._rows) if row]
    assert not view.chinese_overflow and not view.has_next_page
    view.complete_page()
    for i, x, y in rows:
        assert (view._rows[i].origin_x, view._rows[i].origin_y) == (x, y)
    assert not view.growing and view.page_text == COMPLETE
    assert not view.chinese_overflow and not view.has_next_page
    render(view, zh=COMPLETE, **{**style, "show_russian": not russian})
    view._on_configure(SimpleNamespace(width=width + 10, height=270))
    assert view.page_text == COMPLETE and not view.growing


@pytest.fixture
def display(view, monkeypatch):
    from unittest.mock import Mock
    from live_subtitles.gui import app
    from live_subtitles.gui.controller import DemoOverlayController
    from live_subtitles.gui.overlay import OverlayRenderer
    from live_subtitles.gui.state import SubtitleViewState

    view._on_configure(SimpleNamespace(width=1800, height=270))
    state = SubtitleViewState(show_russian=True)
    state.set_status("Listening... Test")
    root = SimpleNamespace()
    renderer = OverlayRenderer(root, status_widget=None, subtitle_view=view)
    overlay = SimpleNamespace(subtitle_view=view, render=lambda: renderer.render_captions(state))
    overlay.set_running = lambda *a, **kw: overlay.render()
    monkeypatch.setattr(app, "SubtitleOverlay", lambda *a, **kw: overlay)
    gui = app.GuiRuntime(root, state, DemoOverlayController(), ui_poll_ms=20, clock=lambda: view._test_now[0])
    gui.archive = Mock()

    def poll(now, *events):
        view._test_now[0] = now
        for event in events:
            assert gui.controller.events.put(event)
        gui._consume_events()

    return gui, poll


def final_event(number, at, text=COMPLETE):
    from live_subtitles.gui.events import SubtitleEvent
    duration = 7. if number == 1 else .5
    end = 7. + (number - 1) * .5
    return SubtitleEvent(number, "Сначала рассмотрим первую группу данных.", text,
                         duration, .1, .7, at, end - duration, end)


@pytest.mark.parametrize("same_poll", [False, True])
def test_full_arrival_paints_immediately_and_stop_finishes_only_the_pending_addition(display, view, same_poll):
    from live_subtitles.gui.events import ChineseClause, RussianConfirmed, StoppedEvent

    gui, poll = display
    first = final_event(1, 8.)
    poll(7.5, RussianConfirmed(1, first.russian_text, 0., 7., 7.5))
    events = [ChineseClause(1, OPENING, 7.999)] if same_poll else []
    poll(8., *events, first)
    assert view.page_text == OPENING and view.growing
    assert gui.state.reading.leading is None and gui.state.reading.current.end_seconds == 7.
    assert gui.state.visible_ids == (1, 1)
    assert gui.controller.metrics.displayed_subtitles == 1
    assert OPENING in gui._caption_texts()
    poll(8.2, StoppedEvent("done", 8.2))
    assert view.page_text == OPENING
    poll(10.2)
    assert view.page_text == COMPLETE and not view.growing and not view.has_next_page
    assert gui.state.reading.started == 10.2
    poll(90.)
    assert view.page_text == COMPLETE and gui.controller.metrics.page_turns == 0
    assert gui.archive.save.call_count == 2
    gui.archive.save.assert_called_with(1, 0., 7., first.russian_text, COMPLETE)


def test_busy_display_reveals_remaining_text_without_replacing_it_early(display, view):
    from live_subtitles.gui.events import ChineseClause, RussianConfirmed

    gui, poll = display
    poll(8., final_event(1, 8.))
    assert view.growing
    poll(8.1, RussianConfirmed(2, "Новая группа данных.", 7., 8., 8.1), ChineseClause(2, OPENING, 8.1))
    assert view.page_text == OPENING and not gui.state.reading.leading
    poll(8.6, final_event(2, 8.6), final_event(3, 8.6))
    assert view.page_text == COMPLETE and view.rendered_ids == (1, 1)
    poll(10.09)
    assert view.rendered_ids == (1, 1)
    poll(12.)
    assert view.rendered_ids == (2, 2) and not view.growing and view.page_text == COMPLETE
    poll(16.)
    assert view.rendered_ids == (3, 3) and not gui.state.reading.pending
    assert gui.controller.metrics.displayed_subtitles == 3 and not gui.state.reading.skipped


def test_prefix_reading_time_starts_only_after_render_finishes(display, view):
    from live_subtitles.gui.events import ChineseClause, RussianConfirmed

    gui, poll = display
    event = final_event(1, 8.2, OPENING + "对这些数据进行检查，" * 4)
    poll(6., RussianConfirmed(1, event.russian_text, 0., 7., 6.))
    render_now = gui.overlay.render

    def delayed():
        render_now()
        view._test_now[0] = 8.14

    gui.overlay.render = delayed
    poll(6.64, ChineseClause(1, OPENING, 6.64))
    gui.overlay.render = render_now
    assert gui.state.reading.leading_since == 8.14
    poll(8.2, event, final_event(2, 8.2), final_event(3, 8.2))
    assert view.page_text == OPENING
    poll(8.72)
    assert view.page_text == event.chinese_text
    poll(10.3)
    assert view.rendered_ids == (1, 1)
    poll(13.)
    assert view.rendered_ids == (2, 2)


def test_first_page_equal_to_streamed_clause_is_one_continuous_exposure(display, view):
    from live_subtitles.caption_options import CaptionOptions
    from live_subtitles.gui.events import ChineseClause, RussianConfirmed

    gui, poll = display
    gui.state.captions = CaptionOptions("single")
    view._on_configure(SimpleNamespace(width=660, height=240))
    part = "我们先看这个例子，"
    event = final_event(1, 8.7, part + "LEFT OUTER JOIN返回了所有用户的信息。")
    poll(7.5, RussianConfirmed(1, event.russian_text, 0., 7., 7.5))
    poll(8., ChineseClause(1, part, 8.))
    assert gui.state.reading.leading and view.page_text == part
    poll(8.7, event)
    poll(9.35)
    assert not gui.state.reading.leading and view.page_text == part and view.has_next_page
    assert gui.state.reading.started == 8.
    poll(10.4)
    assert view.page_text.startswith("LEFT OUTER JOIN")


def test_reflow_of_an_opening_never_restarts_the_reveal(display, view):
    gui, poll = display
    poll(8., final_event(1, 8.))
    assert view.growing
    view._on_configure(SimpleNamespace(width=430, height=220))
    poll(8.4)
    assert view.has_next_page and not view.growing
    view._on_configure(SimpleNamespace(width=1800, height=220))
    poll(8.9)
    assert not view.growing and view.page_text == COMPLETE and gui.state.reading.started == 8.9
    poll(13., final_event(2, 13.))
    assert view.growing
    view._test_now[0] = 14.55
    gui.clear()
    poll(16.)
    assert not view.page_text and not view.growing
    assert gui.controller.metrics.manual_interrupted_displays == 1


@pytest.mark.parametrize("layout, width, part, tail", [
    ("single", 762, "现在可以开始处理，", "现在我们需要计算一系列命令的执行结果。我们在这里可以看到数据统计结果。"),
    ("double", 660, "我们看下一个案例。", "系统从数据库管理系统中读取了数据，现在我们需要计算一系列命令的执行结果。"
                                     "数据库管理系统中的第一张表叫做客户表。"),
    ("double", 1400, "观察第一个例子，", "注意图表中的每一个数字和坐标轴上对应的刻度。" * 5),
])
def test_crowded_continuation_does_not_displace_a_visible_clause(view, layout, width, part, tail):
    from live_subtitles.caption_options import CaptionOptions

    style = dict(options=CaptionOptions(layout))
    view._on_configure(SimpleNamespace(width=width, height=240))
    assert view.fits_clause(part, 5)
    render(view, zh=part, leading_words=5, **style)
    first = view._rows[1]
    render(view, zh=part + tail, **style)
    assert view.page_lines[0].startswith(part) and view.has_next_page
    assert not view.chinese_overflow and view._rows[1] == first
    seen = view.page_text
    while view.has_next_page:
        view.next_page()
        seen += view.page_text
    assert seen == part + tail


def test_pending_continuation_remains_readable_even_with_a_full_backlog(display, view):
    from live_subtitles.gui.events import ChineseClause, RussianConfirmed
    from live_subtitles.gui.reading import MAX_PENDING

    gui, poll = display
    first = final_event(1, 8.05)
    poll(8., RussianConfirmed(1, first.russian_text, 0., 7., 7.5), ChineseClause(1, OPENING, 8.))
    poll(8.05, first)
    poll(8.1, *(final_event(i, 8.1) for i in range(2, MAX_PENDING + 2)))
    assert view.page_text == OPENING
    poll(8.7)
    assert view.page_text == COMPLETE and view.rendered_ids == (1, 1)
    seen = [1]
    for step in range(1, 1000):
        poll(8.7 + step * .1)
        if view.rendered_ids[1] != seen[-1]:
            assert view.page_text == COMPLETE and not view.growing
            seen.append(view.rendered_ids[1])
        if not gui.state.reading.pending:
            break
    assert seen == list(range(1, MAX_PENDING + 2))
    assert gui.controller.metrics.auto_skipped_displays == gui.state.reading.skipped == 0


def test_hidden_portion_of_clause_gets_no_reading_credit(display, view):
    from live_subtitles.caption_options import CaptionOptions
    from live_subtitles.gui.events import ChineseClause, RussianConfirmed

    gui, poll = display
    gui.state.captions = CaptionOptions("single")
    event = final_event(1, 10., OPENING + "再把另一组数据的每项结果逐一写下来，方便接下来的比较。")
    poll(8., RussianConfirmed(1, event.russian_text, 0., 7., 7.5), ChineseClause(1, OPENING, 8.))
    view._on_configure(SimpleNamespace(width=270, height=240))
    poll(8.05)
    assert view.has_next_page and view.page_text != OPENING
    view._on_configure(SimpleNamespace(width=1800, height=240))
    poll(9.97)
    poll(10., event, final_event(2, 10.), final_event(3, 10.))
    poll(10.6)
    assert view.page_text == event.chinese_text
    poll(12.45)
    assert view.rendered_ids == (1, 1)
    poll(14.)
    assert view.rendered_ids == (2, 2)
