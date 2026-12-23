"""A first clause can borrow idle time but never replace a final page early."""
from types import SimpleNamespace as Stub
import threading

import pytest

from live_subtitles.gui.app import GuiRuntime
from live_subtitles.gui.events import ChineseClause, SegmentErrorEvent, StoppedEvent
from live_subtitles.gui.session_view import apply_session_event
from live_subtitles.gui.single_line import SingleLineSubtitleView
from live_subtitles.gui.state import SubtitleEntry, SubtitleViewState
from live_subtitles.realtime.confirmed_speech import ConfirmedSpeech
from live_subtitles.realtime.segment_processor import QueuedSegment, SegmentProcessor
from live_subtitles.translation.streaming import Continuation


def entry(index, at, text="前一页最后一句话"):
    return SubtitleEntry(index, "Пример.", text, at, None, None)


def linked_cue(i, *, starts=None, joins=True, forced=False):
    start = float(i) if starts is None else starts
    segment = ConfirmedSpeech(i * 16000, (i + 1) * 16000, start, i + 1., forced,
                              "Мы уже получили ответ,", .01, joins_next=joins)
    return QueuedSegment(i, segment, i + 1., i + 1.)


@pytest.mark.parametrize("starts,index,joins,forced,linked", [
    (2., 2, True, False, True), (2.01, 2, True, False, False),
    (2., 3, True, False, False), (2., 2, False, False, False), (2., 2, True, True, False),
])
def test_bilingual_link_stops_at_gaps_forced_boundaries_and_one_hop(starts, index, joins, forced, linked):
    calls = []

    def translate(source, **kwargs):
        calls.append(kwargs.get("continuation"))
        return "已经获得结果，", Stub(translation_seconds=.01)

    proc = SegmentProcessor(Stub(translator=None, translate_text=translate), smart_segments=True)
    first = proc._process(linked_cue(1, joins=joins, forced=forced))
    proc._process(linked_cue(index, starts=starts))
    assert calls == [None, Continuation(first.russian_text, first.chinese_text) if linked else None]
    if linked:
        proc._process(linked_cue(index + 1))
        assert calls[-1] is None


def test_prediction_for_a_connected_clause_never_serves_a_different_context():
    links = []

    def translate(source, **kwargs):
        links.append(kwargs.get("continuation"))
        return "已经获得结果，", Stub(translation_seconds=.01)

    p = SegmentProcessor(Stub(translator=Stub(actual_device="Vulkan0"), translate_text=translate),
                         smart_segments=True)
    p._process(linked_cue(1))
    item = linked_cue(2, starts=2.2)
    p._pretranslate(2, item.segment.russian_text, 2.)
    p._process(item)
    assert len(links) == 3 and links[1] and links[2] is None
    assert p.metrics().pretranslation_hits == 0


def projection(state, event):
    return apply_session_event(state, None, event, running=True, closing=False, fatal_message="")


def test_prefix_never_steals_a_page_or_a_place_in_the_queue():
    state = SubtitleViewState(show_russian=True)
    queue = state.reading
    state.add_subtitle(entry(1, 2.))
    state.confirm_source(2, "Это следующий пример.")
    state.show_clause(2, "这是下一个例子，", 2.)
    assert not queue.leading and len(queue.pending) == 1
    assert queue.advance(2.).index == 1
    state.show_clause(2, "这是下一个例子，", 3.4)
    assert not queue.leading and state.visible_ids == (1, 1)
    state.show_clause(2, "这是下一个例子，", 3.6)
    state.show_clause(2, "覆盖之前的字幕", 3.7)
    state.confirm_source(3, "Что дальше?")
    assert state.russian_line == "Это следующий пример."
    assert state.chinese_line == "这是下一个例子，"
    assert state.visible_ids == (2, 2)
    assert not queue.pending and queue.current.index == 1 and queue.started == 2.
    final = SubtitleEntry(2, "Это следующий пример.", "这是下一个例子，我们来算一遍。", 3.8, .5, 2.)
    state.add_subtitle(final)
    assert queue.advance(3.8) == final
    assert state.chinese_line == final.chinese_text and not queue.leading
    assert queue.started == 3.8 and not queue.due(5.2)
    assert queue.skipped == 0


@pytest.mark.parametrize("message", [
    SegmentErrorEvent(2, "translation", "unavailable", 2.),
    StoppedEvent("stop", 2.),
])
def test_error_discards_only_the_inflight_prefix(message):
    state = SubtitleViewState()
    state.add_subtitle(entry(1, .1))
    state.reading.advance(.1)
    state.confirm_source(2, "Дальше")
    state.show_clause(2, "例子还没讲完，", 1.8)
    assert state.visible_ids == (2, 2)
    assert not projection(state, SegmentErrorEvent(3, "backlog", "other", 1.9))
    assert state.visible_ids == (2, 2)
    assert not projection(state, message)
    assert state.visible_ids == (1, 1)
    assert state.chinese_line == entry(1, .1).chinese_text


def test_clear_and_session_end_cannot_resurrect_or_hide_pending_text():
    state = SubtitleViewState()
    state.confirm_source(1, "Старый пример.")
    state.clear()
    state.show_clause(1, "旧的内容，", 2.)
    assert state.add_subtitle(entry(1, 3.))
    assert not state.chinese_line and not state.reading.pending
    state.confirm_source(2, "Новая часть.")
    state.show_clause(1, "过期的字幕", 3.)
    assert not state.chinese_line
    state.show_clause(2, "新的部分开始了，", 4.)
    state.add_subtitle(entry(2, 5., "新的部分开始了，先看例子。"))
    projection(state, StoppedEvent("stop", 5.))
    assert state.reading.advance(5.) == entry(2, 5., "新的部分开始了，先看例子。")
    assert not state.reading.leading


def test_a_later_confirmation_does_not_prevent_a_slow_clause_pairing_with_its_source():
    state = SubtitleViewState(show_russian=True)
    state.add_subtitle(entry(1, 1.))
    state.reading.advance(1.)
    state.confirm_source(2, "Работа продолжалась три часа.")
    state.confirm_source(3, "Начало следующего примера.")
    state.show_clause(3, "这句话还要再等，", 8.)
    assert state.visible_ids == (1, 1)
    state.show_clause(2, "这项工作持续了三个小时，", 8.)
    assert state.russian_line == "Работа продолжалась три часа."
    assert state.visible_ids == (2, 2)
    final = SubtitleEntry(2, state.russian_line, state.chinese_line + "现在完成了。", 10., .8, 4.)
    assert state.add_subtitle(final) and state.reading.advance(10.) == final
    state.show_clause(2, "不得回退到前文，", 14.)
    assert not state.reading.leading
    state.show_clause(3, "这是下一个例子，", 14.)
    assert state.visible_ids == (3, 3) and state.russian_line == "Начало следующего примера."
    state.clear()
    state.show_clause(3, "这是下一个例子，", 15.)
    assert not state.chinese_line and not state._waiting_sources


def test_failed_source_does_not_block_future_clauses_or_return_after_stop():
    state = SubtitleViewState()
    state.confirm_source(1, "Первая строка.")
    state.confirm_source(2, "Вторая строка.")
    projection(state, SegmentErrorEvent(1, "translation", "unavailable", 1.))
    state.show_clause(1, "旧消息不能恢复，", 3.)
    assert not state.reading.leading
    state.show_clause(2, "再看看第二行，", 4.)
    assert state.visible_ids == (2, 2)
    projection(state, StoppedEvent("stop", 5.))
    state.show_clause(2, "再看看第二行，", 6.)
    assert not state._waiting_sources and not state.chinese_line


def test_bounded_source_lookup_cannot_drop_or_delay_final_captions():
    from live_subtitles.gui.reading import MAX_PENDING

    state = SubtitleViewState()
    for i in range(1, MAX_PENDING + 2):
        state.confirm_source(i, f"Запрос {i}")
    assert len(state._waiting_sources) == MAX_PENDING
    state.show_clause(1, "旧的关联已到期，", 1.)
    assert not state.reading.leading
    for i in range(1, MAX_PENDING + 2):
        final = SubtitleEntry(i, f"Запрос {i}", f"请求 {i}", i * 3., 1., 2.)
        assert state.add_subtitle(final)
        assert state.reading.advance(i * 3.) == final
    assert not state._waiting_sources and not state.reading.skipped


def test_render_errors_redact_hidden_final_and_waiting_sources_during_a_clause():
    from live_subtitles.diagnostic_logging import sanitize_diagnostic_text

    state = SubtitleViewState()
    state.add_subtitle(entry(1, .1))
    state.reading.advance(.1)
    for i in (2, 3, 4):
        state.confirm_source(i, f"Следующее предложение {i}.")
    state.show_clause(2, "这里先显示第一句，", 5.)
    sensitive = GuiRuntime._caption_texts(Stub(state=state))
    assert len(sensitive) == 6
    assert "前一页最后一句话" in sensitive and "Следующее предложение 3." in sensitive
    assert "这里先显示第一句，" in sensitive
    text = sanitize_diagnostic_text(" / ".join(sensitive), sensitive_text=sensitive)
    assert all(caption not in text for caption in sensitive)
    state.clear()
    assert not GuiRuntime._caption_texts(Stub(state=state))


def test_widget_refuses_prefix_if_space_is_tight_or_page_turn_pending():
    fake = Stub(has_next_page=False, effective_chinese_font_size=34, PADDING=6, _options=Stub(layout="double"),
                _size=(800, 160), _caption_width=lambda text: 34 * len(text))
    assert SingleLineSubtitleView.fits_clause(fake, "可以继续看下一行，", 20)
    assert not SingleLineSubtitleView.fits_clause(fake, "已经没有足够的空间容纳所有文字了，", 20)
    assert not SingleLineSubtitleView.fits_clause(fake, "可以继续看下一行，", 0)
    fake._options.layout = "single"
    assert not SingleLineSubtitleView.fits_clause(fake, "可以继续看下一行，", 20)
    assert not SingleLineSubtitleView.fits_clause(fake, "可以继续看下一行，", 7)
    assert SingleLineSubtitleView.fits_clause(fake, "可以继续看下一行，", 6)
    fake.has_next_page = True
    assert not SingleLineSubtitleView.fits_clause(fake, "可以继续看下一行，", 6)


def test_gui_ignores_early_text_on_resize_and_charges_full_budget_after_append():
    state = SubtitleViewState()
    state.set_status("Listening... Test")
    state.add_subtitle(entry(1, 1.))
    queue = state.reading
    queue.advance(1.)
    state.confirm_source(2, "Будет продолжение.")
    view = Stub(page_text="刚刚改变窗口大小", has_next_page=False, fits_clause=lambda text, words: words == 2)
    overlay = Stub(subtitle_view=view)
    app = Stub(overlay=overlay, closing=False, _fatal_message="", state=state, clock=lambda: 4.)
    event = ChineseClause(2, "我们看下一个问题，", 3.9)
    assert not GuiRuntime._consume_event(app, event)
    assert not queue.leading
    app.clock = lambda: 6.
    assert not GuiRuntime._consume_event(app, event)
    assert queue.leading and state.visible_ids == (2, 2)
    view.page_text = event.text
    app.controller = Stub(metrics=Stub(displayed_subtitles=0, render_latencies=set()))
    app._session_active = lambda: True

    def render(*a, **kw):
        view.page_text = state.chinese_line

    overlay.set_running = render
    GuiRuntime._advance_display(app)
    assert queue.started == 4. and not app.controller.metrics.displayed_subtitles
    state.add_subtitle(entry(2, 6., event.text + "请大家继续思考。"))
    view.has_next_page = True  # shrinking the window while the prefix was up
    GuiRuntime._advance_display(app)
    assert queue.started == 6. and not queue.leading
    assert app.controller.metrics.displayed_subtitles == 1


def test_result_measures_one_prefix_even_if_backend_retries():
    clauses = []
    source = ConfirmedSpeech(0, 16000, 0., 1., False, "Длинный пример.", 0.)

    def translate(text, *, on_clause, previous):
        on_clause("这是一个长例子，")
        on_clause("另一个候选答案，")
        return "这是一个长例子，后面还有一句话。", Stub(translation_seconds=.7)

    p = SegmentProcessor(Stub(translator=None, translate_text=translate), smart_segments=True,
                         on_clause=lambda i, text, at: clauses.append((i, text, at)))
    p.start()
    p.enqueue(1, source)
    p.finish()
    result, = p.results
    assert clauses == [(1, "这是一个长例子，", result.first_clause_at)]
    assert result.clause_matches and result.first_clause_at <= result.chinese_ready_at


def test_busy_prefill_slot_is_replaced_and_yields_to_a_confirmation():
    entered, release = threading.Event(), threading.Event()
    actions = []

    def prefill(text, context):
        actions.append(("warm", text))
        entered.set()
        assert release.wait(3)
        return True

    def translate(text):
        actions.append(("confirmed", text))
        return "最终译文。", Stub(translation_seconds=.1)

    translator = Stub(actual_device="cpu", prefill=prefill)
    proc = SegmentProcessor(Stub(translator=translator, translate_text=translate), smart_segments=True)
    proc.start()
    try:
        proc.pretranslate("Первое предложение")
        assert entered.wait(2)
        proc.pretranslate("Вариант один")
        proc.pretranslate("Вариант два")
        proc.enqueue(1, ConfirmedSpeech(0, 16000, 0., 1., False, "Подтверждение.", 0.))
    finally:
        release.set()
        proc.finish()
    assert actions == [("warm", "Первое предложение"), ("confirmed", "Подтверждение.")]
    assert proc.metrics().prefills == 1 and not proc.metrics().pretranslation_hits
    assert proc.results[0].chinese_text == "最终译文。"
