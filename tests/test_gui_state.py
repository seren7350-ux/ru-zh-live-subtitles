from __future__ import annotations

from dataclasses import FrozenInstanceError

import pytest

from live_subtitles.gui.events import PreparingEvent
from live_subtitles.gui.reading import ReadingQueue
from live_subtitles.gui.state import SubtitleEntry, SubtitleViewState


def entry(index: int) -> SubtitleEntry:
    return SubtitleEntry(index, f"ru-{index}", f"zh-{index}", float(index), 0.1, 0.2)


def test_event_is_immutable() -> None:
    event = PreparingEvent("preparing", 1.0)
    with pytest.raises(FrozenInstanceError):
        event.message = "changed"  # type: ignore[misc]


def test_state_defaults_and_status_flags() -> None:
    state = SubtitleViewState()
    assert state.captions.layout == 'double' and state.auto_start
    assert state.opacity == 0.88
    assert not state.show_russian and state.topmost and state.borderless
    assert state.position == "bottom"
    assert not state.settings_visible
    assert not state.stopping
    assert not state.listening and not state.preparing
    state.begin_session()
    assert state.preparing and not state.listening
    state.set_status("Listening... microphone")
    assert state.listening and not state.preparing


def test_pending_cues_display_in_order_and_release_after_use() -> None:
    state = SubtitleViewState()
    for index in range(1, 6):
        assert state.add_subtitle(entry(index))
    assert [item.index for item in state.reading.pending] == [1, 2, 3, 4, 5]
    for index in range(1, 6):
        state.reading.advance(index * 3.0)
        assert state.reading.current == entry(index)
        assert len(state.reading.pending) == 5 - index


def test_duplicate_index_is_ignored() -> None:
    state = SubtitleViewState()
    assert state.add_subtitle(entry(1))
    assert not state.add_subtitle(entry(1))
    assert len(state.reading.pending) == 1


def test_last_pair_stays_on_screen_until_replaced_or_cleared():
    queue = ReadingQueue()
    queue.pending.append(entry(1))
    assert queue.advance(1.) == entry(1)
    assert queue.advance(5.49) is None and queue.current == entry(1)
    assert queue.advance(5.5) is None and queue.current == entry(1)

    state = SubtitleViewState()
    for reset in (state.clear, state.begin_session):
        reset()
        queue = state.reading
        queue.pending.append(entry(1))
        assert queue.advance(1.) == entry(1)
        assert queue.advance(3600.) is None and queue.current == entry(1)
        queue.pending.append(entry(2))
        assert queue.advance(3600.) == entry(2)


@pytest.mark.parametrize("size,hold", [(3, 1.5), (30, 2.0)])
def test_waiting_translation_cannot_skip_minimum_reading_time(size, hold):
    queue = SubtitleViewState().reading
    queue.pending.append(SubtitleEntry(1, "ru", "字" * size, 0., .1, .2))
    queue.advance(0.)
    upcoming = SubtitleEntry(2, "ru", "译文", .1, .1, .2)
    queue.pending.append(upcoming)
    assert queue.advance(hold - .01) is None
    assert queue.advance(hold) == upcoming


def test_only_the_reading_queue_can_change_chinese() -> None:
    state = SubtitleViewState()
    state.add_subtitle(entry(1))
    assert not state.chinese_line
    state.reading.advance(1.)
    for partial in ("Сле", "Следующая", "", "Следующая фраза"):
        state.preview = partial
        assert state.chinese_line == "zh-1" and state.visible_ids[1] == 1
    state.confirm_source(2, "ru-2")
    state.add_subtitle(entry(2))
    state.reading.advance(1.5)
    assert state.chinese_line == "zh-1"
    state.reading.advance(4.3)
    assert state.chinese_line == "zh-2"
    state.set_segment_error("failure")
    assert state.chinese_line == "zh-2"
    state.clear()
    assert not state.chinese_line


def test_clear_removes_only_in_memory_text_and_error() -> None:
    state = SubtitleViewState()
    state.add_subtitle(entry(1))
    state.set_segment_error("failure")
    state.clear()
    assert not state.reading.pending and not state.reading.current
    assert state.latest_error == ""
    assert state.status == "Ready"


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"opacity": -0.01}, "opacity"),
        ({"opacity": 1.01}, "opacity"),
        ({"text_opacity": -0.01}, "opacity"),
        ({"text_opacity": 1.01}, "opacity"),
        ({"chinese_font_size": 15}, "Chinese"),
        ({"russian_font_size": 49}, "Russian"),
    ],
)
def test_state_bounds(kwargs: dict[str, object], message: str) -> None:
    with pytest.raises(ValueError, match=message):
        SubtitleViewState(**kwargs)  # type: ignore[arg-type]


def test_segment_error_does_not_replace_successful_subtitle() -> None:
    state = SubtitleViewState()
    state.add_subtitle(entry(1))
    state.set_segment_error("Segment 2: translation failed")
    assert state.reading.advance(1.) == entry(1)
    assert state.chinese_line == 'zh-1'
    assert "translation failed" in state.latest_error


def test_background_and_text_opacity_are_independent_including_zero() -> None:
    state = SubtitleViewState(background_opacity=0.0, text_opacity=1.0, text_outline=True)
    assert state.opacity == state.background_opacity == 0.0
    assert state.text_opacity == 1.0 and state.text_outline and state.toolbar_visible
    state.background_opacity = 1.0
    state.text_opacity = 0.0
    state.toolbar_visible = False
    state.begin_session()
    state.clear()
    assert state.opacity == 1.0 and state.text_opacity == 0.0
    assert state.text_outline and not state.toolbar_visible


@pytest.mark.parametrize("name", ["top", "bottom", "floating"])
def test_position_state_accepts_presets(name: str) -> None:
    state = SubtitleViewState()
    state.set_position(name)
    assert state.position == name
