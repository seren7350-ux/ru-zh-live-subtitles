"""Versioned presentation settings, pagination, and independent display timing."""
from dataclasses import asdict
import json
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


def test_fresh_install_and_legacy_migration_use_the_same_safe_defaults(tmp_path):
    prefs = Preferences(tmp_path / "saved.json")
    args = SimpleNamespace(opacity=.7, chinese_font_size=28, russian_font_size=18,
                           show_russian=True, topmost=False, borderless=True)
    args.saved_preferences = prefs.load()
    assert _state_from_args(args).captions == CaptionOptions()
    assert not prefs.path.exists()
    for values in ({}, {"opacity": .7, "ui_language": "zh"}):
        prefs.save(values)
        args.saved_preferences = prefs.load()
        migrated = _state_from_args(args)
        assert migrated.captions == CaptionOptions()
        assert migrated.opacity == .7 and migrated.show_russian
    for old_mode in ("study", "reading", "live", None, {"bad": "input"}):
        old = dict(mode=old_mode, layout="single", long_text="scroll", separate_preview=True,
                   strict=True, min_hold=2.3, smart_segments=False, pretranslate=False)
        prefs.path.write_text(json.dumps({"version": 1, "preferences": {
            "captions": old, "show_russian": True, "ui_language": "ru", "translation_mode": "cpu",
            "history_lines": 45, "opacity": .7,
        }}), encoding="utf-8")
        args.saved_preferences = prefs.load()
        chosen = CaptionOptions("single", False, False)
        assert _state_from_args(args).captions == chosen
        expected = dict(captions=asdict(chosen), show_russian=True, ui_language="ru",
                        translation_mode="cpu", opacity=.7)
        assert args.saved_preferences == expected
        prefs.save(args.saved_preferences)
        assert json.loads(prefs.path.read_text("utf8"))["preferences"] == expected


@pytest.mark.parametrize("values", [
    None, "live", {"mode": [], "strict": 1, "layout": 2, "long_text": True},
    {"min_hold": float("nan"), "catchup_after": False, "smart_segments": "no"},
    {"min_hold": 4.1, "catchup_after": 8.1, "preview_label": 0},
    {"min_hold": .9, "catchup_after": 1.9, "long_text": "scroll", "layout": "double"},
])
def test_options_recover_individually(values):
    assert CaptionOptions.load(values) == CaptionOptions()


def test_only_valid_legacy_settings_survive_independently():
    assert CaptionOptions.load({"mode": "study", "layout": ["single"], "pretranslate": False,
                                "smart_segments": 0}) == CaptionOptions(pretranslate=False)
    assert CaptionOptions.load({"layout": "single", "pretranslate": "false",
                                "smart_segments": False}) == CaptionOptions("single", False, True)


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
                                   "µs", "°C", "230 kWh", "80 mmHg", "4.5 ns", "1 µm",
                                   "LEFT JOIN", "ORDER BY", "IS NOT NULL", "CREATE TABLE", "COUNT(*)",
                                   "getName()", "users.id", "user.getId()", "app.proto", "UTF-8", "TCP/IP",
                                   "Python 3.11", "64 MiB", "32 GB/s", "a != b", "数据库管理系统", "当且仅当"])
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


@pytest.mark.parametrize("rows,width", [(1, 12), (2, 6)])
def test_equal_word_breaks_balance_pages_without_adding_a_turn(monkeypatch, rows, width):
    from live_subtitles.gui import pagination

    # Twelve characters would leave one short word on the retained page.
    text = "介绍网络协议以及数据传输方式"
    monkeypatch.setattr(pagination, "word_boundaries", lambda _: set(range(2, len(text) + 1, 2)))
    a, b = paginate(text, width, rows, len)
    assert sorted([len(a.text), len(b.text)]) == [6, 8]
    assert a.text + b.text == text
    assert a.end == b.start


def test_balancing_preserves_sentences_and_does_not_manufacture_word_breaks(monkeypatch):
    from live_subtitles.gui import pagination

    assert paginate("最后再演示一次。结束。", 8, 1, len)[0].text == "最后再演示一次。"
    text = "继续分析网络和数据库"
    monkeypatch.setattr(pagination, "word_boundaries", lambda _: {2, 7, len(text)})
    a, b = paginate(text, 8, 1, len)
    assert (a.text, b.text) == ("继续分析网络和", "数据库")


def test_balancing_works_back_from_the_last_of_three_pages(monkeypatch):
    from live_subtitles.gui import pagination

    text = "页面" * 13
    monkeypatch.setattr(pagination, "word_boundaries", lambda _: set(range(2, len(text) + 1, 2)))
    pages = paginate(text, 6, 2, len)
    assert len(pages) == 3
    assert min(len(p.text) for p in pages) >= 6
    assert "".join(p.text for p in pages) == text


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


def test_realtime_pair_and_new_source_do_not_compete():
    state = SubtitleViewState(show_russian=True)
    state.preview = "первая"
    assert state.russian_line == "первая" and not state.chinese_line
    state.add_subtitle(entry(1))
    state.reading.advance(0.)
    for i in range(2, 9):
        state.confirm_source(i, f"русский {i}")
        state.preview = f"новая {i}"
        state.add_subtitle(entry(i))
        assert state.visible_ids == (1, 1)
        assert state.russian_line == "русский 1" and state.chinese_line == "中文 1"
    state.set_status("Stopped")
    for i in range(2, 9):
        assert state.reading.advance(i * 2.) == entry(i)
        assert state.visible_ids == (i, i)
    assert not state.reading.pending and state.reading.skipped == 0
    assert state.reading.advance(300.) is None and state.chinese_line == "中文 8"


def test_cleared_sources_can_be_archived_without_reappearing():
    state = SubtitleViewState()
    state.confirm_source(2, "русский 2")
    state.clear()
    assert state.add_subtitle(entry(2)) and not state.reading.pending
    assert not state.add_subtitle(entry(2))
    assert not state.russian_line and not state.chinese_line
    state.begin_session()
    assert state.add_subtitle(entry(1)) and state.reading.advance(0.) == entry(1)


def test_adaptive_hold_waits_for_real_paint_even_on_identical_pages():
    queue = ReadingQueue()
    queue.append(entry(1))
    assert queue.advance(10.) == entry(1)
    queue.update_page("数据库" * 10, 10.1, painted=True)
    assert not queue.due(11.6, more_pages=True)
    queue.append(entry(2, 11.))
    assert not queue.due(11.65, more_pages=True)
    assert queue.due(12.6, more_pages=True)
    queue.update_page("数据库" * 10, 12.6, painted=True)
    assert not queue.due(13.9)
    queue.update_page("数据库" * 10, 14.5)
    assert queue.started == 12.6 and queue.advance(14.61) == entry(2, 11.)
    queue.update_page("新", 15.)
    assert not queue.due(16.49) and queue.due(16.5)


def test_bursts_stay_in_order_until_backlog_is_severe():
    from live_subtitles.gui.reading import MAX_PENDING
    queue = ReadingQueue()
    queue.append(entry(1))
    queue.advance(0.)
    for i in range(2, MAX_PENDING + 2):
        queue.append(entry(i, .1 * i))
    assert queue.skipped == 0 and len(queue.pending) == MAX_PENDING
    queue.append(entry(MAX_PENDING + 2, 10.))
    assert queue.skipped == 1 and len(queue.pending) == MAX_PENDING and queue.pending[0].index == 3
    assert queue.current == entry(1)
    queue.append(entry(MAX_PENDING + 3, 40.))
    assert len(queue.pending) == 12
    assert queue.skipped == MAX_PENDING + 2 - 12
    assert queue.current == entry(1)
    assert [e.index for e in queue.pending] == list(range(MAX_PENDING - 8, MAX_PENDING + 4))


def test_remaining_start_stop_shortcuts_are_window_scoped():
    from live_subtitles.gui.commands import bind_start_stop
    called, bindings = [], {}
    bind_start_stop(SimpleNamespace(bind=bindings.__setitem__), lambda: called.append(True))
    assert set(bindings) == {"<F8>", "<Control-space>"}
    assert all(callback(None) == "break" for callback in bindings.values())
    assert len(called) == 2
