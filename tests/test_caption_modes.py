"""Versioned presentation settings, pagination, and independent display timing."""
from dataclasses import asdict, replace
from types import SimpleNamespace

import pytest

from live_subtitles.caption_options import CaptionOptions
from live_subtitles.gui.app import _state_from_args
from live_subtitles.gui.pagination import paginate
from live_subtitles.gui.reading import ReadingQueue
from live_subtitles.gui.state import SubtitleEntry, SubtitleViewState
from live_subtitles.preferences import Preferences


def entry(index, now=0.):
    return SubtitleEntry(index, f"русский {index}", f"中文 {index}", now, .2, .6)


def test_fresh_install_and_legacy_migration_are_distinct(tmp_path):
    prefs = Preferences(tmp_path / "saved.json")
    args = SimpleNamespace(history_lines=20, opacity=.7, chinese_font_size=28, russian_font_size=18,
                           show_russian=True, topmost=False, borderless=True, preferences=prefs)
    args.saved_preferences = prefs.load()
    assert _state_from_args(args).captions == CaptionOptions()
    assert not prefs.path.exists()
    for values in ({}, {"opacity": .7, "ui_language": "zh"}):
        prefs.save(values)
        args.saved_preferences = prefs.load()
        migrated = _state_from_args(args)
        assert migrated.captions == CaptionOptions().for_mode("reading")
        assert not migrated.captions.paginated
        assert migrated.opacity == .7
    args.caption_mode = "study"
    assert _state_from_args(args).captions.aligned
    chosen = replace(CaptionOptions(), show_latency=True, strict=True, min_hold=2.3,
                     separate_preview=True, smart_segments=False, pretranslate=False, catchup_after=4.3)
    prefs.save({"captions": asdict(chosen)})
    args.saved_preferences = prefs.load()
    args.caption_mode = None
    assert _state_from_args(args).captions == chosen


@pytest.mark.parametrize("values", [
    None, "live", {"mode": [], "strict": 1, "layout": 2, "long_text": True},
    {"min_hold": float("nan"), "catchup_after": False, "smart_segments": "no"},
    {"min_hold": 4.1, "catchup_after": 8.1, "preview_label": 0},
    {"min_hold": .9, "catchup_after": 1.9, "long_text": "scroll", "layout": "double"},
])
def test_options_recover_individually(values):
    assert CaptionOptions.load(values) == CaptionOptions()


def test_layout_choices_and_mode_changes():
    live = CaptionOptions()
    assert live.updated("mode", "live") is live
    paged = live.updated("layout", "single")
    assert paged.paginated
    scrolling = live.updated("long_text", "scroll")
    assert scrolling.layout == "single" and not scrolling.paginated
    assert scrolling.updated("layout", "double") == live
    assert scrolling.for_mode("study").aligned
    assert not scrolling.for_mode("study").for_mode("live").aligned
    assert live.updated("strict", True).for_mode("study").for_mode("reading").aligned
    assert CaptionOptions.load({"mode": "reading", "min_hold": 4, "catchup_after": 2}) == replace(
        live.for_mode("reading"), min_hold=4., catchup_after=2.)
    with pytest.raises(ValueError):
        live.for_mode("unknown")


@pytest.mark.parametrize("rows", [1, 2])
def test_exact_pixel_fits_must_never_generate_extra_pages(rows):
    for n in range(1, 65):
        text = "中" * n
        pages = paginate(text, n, rows, len)
        assert len(pages) == 1 and pages[0].lines == (text,)
        if rows == 2 and n % 2 == 0:
            assert len(paginate(text, n // 2, rows, len)) == 1
    assert paginate("", 5, rows, len) == ()
    assert paginate("abc", 0, rows, len) == ()
    with pytest.raises(ValueError):
        paginate("abc", 4, 3, len)


def test_natural_breaks_and_final_pair():
    text = "今天我们讨论线性算子，以及它们在空间中的应用。"
    assert paginate(text, 14, 2, len)[0].lines == ("今天我们讨论线性算子，", "以及它们在空间中的应用。")
    assert paginate("明白了。", 12, 2, len)[0].lines == ("明白了。",)
    pair = paginate("一二三四五六七八九十。", 10, 2, len)[0].lines
    assert len(pair) == 2 and min(map(len, pair)) >= 5


@pytest.mark.parametrize("token", ["220 伏特", "220 V", "-12.5 km/h", "3.14π", "x² + y² = z²",
                                   "a >= b", "f(x) = x² + 1", "√(x² + y²)", "(a + b) / c", "120 千米/小时",
                                   "3 × 10⁸ m/s", "3.5 m/s²", "3.14 GHz", "x = 3.14 kg", "MathCAD", "оператор", "1.5e-4", "25 ℃", "42%",
                                   "x ∈ ℝⁿ", "√2", "√n", "n → ∞", "x · y", "A ⊆ ℂ",
                                   "µs", "°C", "230 kWh", "80 mmHg", "4.5 ns", "1 µm"])
def test_atomic_tokens_move_to_fresh_line_if_they_fit(token):
    exact = paginate(token + "，得证。", len(token), 2, len)
    assert exact[0].lines[0] == token
    text = "这个例子用到了" + token + "作为例子。"
    for width in range(len(token) + 1, len(token) + 7):
        pages = paginate(text, width, 2, len)
        assert any(token in line for page in pages for line in page.lines)
        assert all(len(line) <= width for page in pages for line in page.lines)
        assert "".join(p.text for p in pages) == text


@pytest.mark.parametrize("rows", [1, 2])
def test_pagination_offsets_preserve_all_content_even_when_a_token_is_wider_than_the_view(rows):
    text = "看这里，𝐗 = 2000 毫秒。然后讨论 ABCDEFGHIJKLMNOPQRSTUVWXYZ，再比较（结果）和预期。"
    def width(s):
        return sum(2 if ord(c) > 127 else 1 for c in s)
    for limit in range(2, 32):
        pages = paginate(text, limit, rows, width)
        assert "".join(p.text for p in pages) == text
        assert all(p.text == text[p.start:p.end] and 1 <= len(p.lines) <= rows for p in pages)
        assert all(width(line) <= limit for p in pages for line in p.lines)


@pytest.mark.parametrize("text,first,limit", [
    ("这正是我们所说的旋转，这并不会改变任何东西。", "这正是我们所说的旋转，", 10),
    ("这是我们的最后一步。接下来可以进行验证。", "这是我们的最后一步。", 8),
    ("讲到“x ∈ ℝⁿ”这个条件时，请注意维数不能为零。", "讲到“x ∈ ℝⁿ”这个条件时，", 10),
])
def test_page_boundaries_keep_clauses_intact_without_extra_pages(text, first, limit, monkeypatch):
    from live_subtitles.gui import pagination

    for use_native in (True, False):
        if not use_native:
            monkeypatch.setattr(pagination, "word_boundaries", lambda _: None)
        a, b = paginate(text, limit, 2, len)
        assert a.text == first
        assert a.end == b.start == len(first)
        assert a.text + b.text == text
        assert all(len(line) <= limit for page in (a, b) for line in page.lines)


def test_optional_word_boundaries_do_not_block_exact_fits(monkeypatch):
    from live_subtitles.gui import pagination

    calls = []

    def suggest(text):
        calls.append(text)
        return {2, 5, 7, 9, 11, len(text)}

    monkeypatch.setattr(pagination, "word_boundaries", suggest)
    phrase = "我们将不再改变这个结论。"
    assert paginate(phrase, len(phrase), 2, len)[0].lines == (phrase,)
    assert not calls
    assert paginate(phrase, 7, 2, len)[0].lines[0] == "我们将不再"
    assert calls == [phrase]
    assert len(paginate(phrase, 6, 2, len)) == 1


def test_word_offsets_are_python_indices_and_native_handles_are_released(monkeypatch):
    from live_subtitles.gui import word_breaks

    calls = []
    ends = iter([2, 4, 6, -1])
    api = SimpleNamespace(ubrk_open=lambda *args: 11, ubrk_next=lambda _: next(ends),
                          ubrk_close=calls.append)
    monkeypatch.setattr(word_breaks, "_word_api", lambda: api)
    assert word_breaks.word_boundaries("𝑿不会改变") == {1, 3, 5}
    assert calls == [11]

    def fail(_kind, _locale, _data, _length, status):
        status._obj.value = 1
        return 12

    api.ubrk_open = fail
    assert word_breaks.word_boundaries("𝑿不会改变") is None
    assert calls == [11, 12]
    api.ubrk_open = lambda *args: None
    assert word_breaks.word_boundaries("空") is None
    assert calls == [11, 12]
    monkeypatch.setattr(word_breaks, "_word_api", lambda: None)
    assert word_breaks.word_boundaries("备用") is None


@pytest.mark.parametrize("mode", ["reading", "study", "live"])
def test_pause_freezes_pair_preview_and_preserves_session(mode):
    options = replace(CaptionOptions().for_mode(mode), separate_preview=True)
    state = SubtitleViewState(captions=options, history_lines=1)
    assert state.add_subtitle(entry(1))
    state.reading.advance(1.)
    state.preview = "ещё"
    before = (state.visible_ids, state.russian_line, state.preview_line)
    assert before == ((1, 1), "русский 1", "ещё") if mode == "study" else before == ((2, 1), "ещё", "")
    state.pause_display(True, 2.)
    for i in range(2, 9):
        assert state.add_subtitle(entry(i, i))
    state.preview = "сейчас"
    assert state.reading.advance(40.) is None
    assert (state.visible_ids, state.russian_line, state.preview_line) == before
    assert len(state.entries) == 1 and state.session_count == 8
    state.pause_display(False, 41.)
    assert state.reading.advance(41.1) is None
    assert state.reading.advance(41.6).index == 2
    assert state.reading.auto_skipped == 0
    state.pause_display(True, 42.)
    state.go_live(43.)
    assert state.reading.advance(43.).index == 8
    assert not state.reading.paused and state.reading.manual_skipped == 5
    assert [cue.index for cue in state.session_entries] == list(range(1, 9))
    state.go_live(44.)
    assert not state.reading.jump_requested
    state.clear()
    assert not state.session_entries and not state.visible_entries and not state.preview
    assert state.captions == options


def test_failed_tail_is_not_revealed_by_pausing_a_finished_session():
    state = SubtitleViewState(captions=CaptionOptions())
    state.add_subtitle(entry(1))
    state.reading.advance(0.)
    state.confirm_source(2, "ошибка")
    state.set_status("Stopped")
    state.pause_display(True, 1.)
    assert state.visible_ids == (1, 1) and state.russian_line == "русский 1"


def test_adaptive_thresholds_minimum_hold_and_first_paint():
    queue = ReadingQueue(options=CaptionOptions())
    queue.pending.extend((entry(1), entry(2), entry(3, 3.), entry(4, 4.)))
    queue.advance(0.)
    queue.units = 32.
    assert queue.hold(.9) > queue.hold(1.) > queue.hold(2.) >= 1.5
    assert queue.decision(1.49, more_pages=True, finished=True) == "hold"
    assert queue.decision(3.1, more_pages=True, finished=True) == "catchup"
    assert queue.advance(3.1).index == 3
    assert queue.auto_skipped == 1
    queue.pending.extend((entry(5, 9.), entry(6, 9.1)))
    assert queue.advance(9.2).index == 6
    assert queue.auto_skipped == 3
    queue.set_paused(True, 10.)
    queue.set_paused(False, 18.)
    assert queue.started == pytest.approx(17.2)
    assert queue.first_shown_at == 9.2


@pytest.mark.parametrize("options", [CaptionOptions().for_mode("reading"), CaptionOptions().for_mode("study"),
                                    replace(CaptionOptions(), adaptive=False)])
def test_no_automatic_skipping_and_final_page_without_successor(options):
    queue = ReadingQueue(options=options, retain_current=True)
    queue.pending.extend(entry(i) for i in range(1, 8))
    for i in range(1, 8):
        assert queue.advance(i * 10.).index == i
    assert queue.decision(81., more_pages=True, finished=False) == "hold"
    assert queue.decision(81., more_pages=True, finished=True) == "turn"
    assert queue.advance(100.) is None
    assert queue.current.index == 7 and queue.auto_skipped == 0


def test_live_leaves_reading_time_for_the_next_page_without_skipping_it():
    queue = ReadingQueue(options=CaptionOptions())
    queue.pending.append(entry(1))
    queue.advance(0.)
    queue.update_page("字" * 21, 0.)
    assert queue.decision(2.2, more_pages=True, finished=True) == "hold"
    assert queue.decision(2.3, more_pages=True, finished=True) == "turn"
    assert queue.decision(2.3, more_pages=False, finished=True) == "hold"
    queue.update_page("尾" * 19, 2.3)
    queue.pending.append(entry(2, 2.6))
    assert queue.decision(3.79, more_pages=False, finished=True) == "hold"
    assert queue.decision(3.95, more_pages=False, finished=True) == "next"
    assert queue.advance(3.95).index == 2 and queue.auto_skipped == 0


def test_page_pacing_respects_custom_minimum_and_non_live_modes():
    queue = ReadingQueue(options=replace(CaptionOptions(), min_hold=3.))
    queue.pending.extend((entry(1), entry(2)))
    queue.advance(0.)
    queue.update_page("字" * 22, 0.)
    assert queue.hold(.5, more_pages=True) == queue.hold(2.5, more_pages=True) == 3.
    queue.options = replace(CaptionOptions(), adaptive=False)
    assert queue.hold(.5, more_pages=True) == queue.hold(4.) == .30 + 22 / 9
    for mode in ("study", "reading"):
        queue.options = CaptionOptions().for_mode(mode).updated("layout", "double")
        assert queue.hold(.5, more_pages=True) == queue.hold(.5) == .30 + 22 / 8
        assert queue.hold(1., more_pages=True) == queue.hold(1.) == .30 + 22 / 10
        assert queue.hold(2., more_pages=True) == queue.hold(2.) == .30 + 22 / 12


def test_scroll_budget_is_proportional_to_actual_travel_and_freezes_on_reflow():
    from live_subtitles.gui.reading import reading_seconds

    queue = ReadingQueue(options=CaptionOptions().for_mode("reading"))
    queue.pending.append(entry(1))
    queue.advance(1.)
    queue.update_page("看" * 30, 1., 1.7)
    full_screen = queue.hold(1.)
    assert full_screen == reading_seconds(30, 6) == 5.55
    queue.update_page("看" * 30, 2., .1)
    assert queue.started == 1. and queue.hold(2.) < full_screen
    queue.set_paused(True, 3.)
    queue.update_page("新" * 7, 12., 0.)
    queue.set_paused(False, 13.)
    assert queue.started == 13. and queue.first_shown_at == 1.
    assert queue.decision(14.4, more_pages=True, finished=True) == "hold"
    assert queue.decision(14.6, more_pages=True, finished=True) == "turn"


def test_binding_callbacks_are_scoped_to_the_window_and_return_break():
    from live_subtitles.gui.commands import bind_caption_commands

    bindings, events = {}, []
    bind_caption_commands(SimpleNamespace(bind=bindings.__setitem__), events.append)
    for sequence in ("<F9>", "<F10>", "<Control-Key-1>", "<Control-Key-2>", "<Control-Key-3>"):
        assert bindings[sequence](None) == "break"
    assert events == ["pause", "latest", "live", "reading", "study"]
