"""Display-only contracts, including sessions without an audio clock."""
from __future__ import annotations

import pytest

from live_subtitles.gui import pagination
from live_subtitles.gui.reading import MAX_READING_RATE, MIN_HOLD, ReadingQueue, reading_units
from live_subtitles.gui.state import SubtitleEntry


@pytest.mark.parametrize("head, tail", [
    ("大家注意关系数据库中的主键和外键。", "然后我们验证新的系统如何工作。"),
    ("用 LEFT OUTER JOIN 联接这两张表，", "然后再按名称排列所有记录。"),
    ("大家先读出黑板上的表达式 x = 3.0 m/s，", "再说明数量级与单位之间的关系。"),
    ("我们需要了解这个部分怎样工作", "以及为什么需要同时计算这两个结果。"),
])
@pytest.mark.parametrize("dictionary", [True, False])
def test_optional_split_uses_natural_boundaries_and_preserves_whole_units(monkeypatch, head, tail, dictionary):
    if not dictionary:
        monkeypatch.setattr(pagination, "word_boundaries", lambda text: None)
    text = head + tail
    assert pagination.opening_end(text, 14.) == len(head)
    assert pagination.opening_end(text, 0.) == 0
    assert pagination.opening_end(text, 22.) == 0


@pytest.mark.parametrize("text", [
    "今天我们来讨论两个例子。",
    "请同学们先把第一组测量结果完整地记在黑板上，然后再看。",
    "所有用户都可以删除数据库记录，除非数据库管理员明确禁止这样做。",
    "我们需要保留第一组测量结果，前提是这组数据仍然符合条件。",
    "“我们先看第一组数据，然后比较第二组的结果，最后得出结论。”",
    '"我们先看第一组数据，然后比较第二组的结果，最后得出结论。"',
    "a_long_expression_which_needs_to_be_treated_as_a_single_identifier",
])
def test_optional_split_never_forces_fragments_or_delays_exceptions(text):
    assert not pagination.opening_end(text, 14.)


def entry(i, received, duration=4., *, latency=.4):
    return SubtitleEntry(i, "один два три четыре пять шесть", "甲" * 16, received, .1, latency,
                         (i - 1) * duration, i * duration)


def feed(queue, durations, spacing=10.):
    for i, duration in enumerate(durations, 1):
        now = i * spacing
        queue.append(entry(i, now, duration))
        assert queue.advance(now) is not None
        yield queue.pace, queue.target_units, queue.hold(now)


def test_pace_tracks_a_sustained_change_gradually_and_ignores_delivery_jitter():
    durations = [8.] * 18 + [2.] * 50 + [8.] * 18
    sampled = list(feed(ReadingQueue(), durations))
    assert sampled == list(feed(ReadingQueue(), durations, spacing=26.))
    pace, target, dwell = zip(*sampled)
    assert pace[17] > pace[18] > pace[30] > pace[67]
    assert pace[67] < pace[68] < pace[-1]
    assert max(abs(a - b) for a, b in zip(pace, pace[1:])) < .2
    assert pace[16] == pytest.approx(pace[17], abs=.001)
    assert target[17] < target[67] and dwell[17] > dwell[67] >= MIN_HOLD
    assert dwell[-1] == pytest.approx(dwell[17], rel=.01)


@pytest.mark.parametrize("start, end", [(None, None), (1., 1.), (2., 1.), (1., float("inf")), (0., float("nan"))])
def test_unusable_source_timestamps_cannot_corrupt_the_clock(start, end):
    queue = ReadingQueue()
    list(feed(queue, [2.] * 10))
    scale = queue.pace
    item = SubtitleEntry(11, "Привет.", "你好。", 120., None, None, start, end)
    queue.append(item)
    assert queue.pace == scale and queue.advance(120.) is item


def test_pressure_reduces_only_discretionary_time_and_suppresses_extra_splits():
    queue = ReadingQueue()
    queue.append(entry(1, 0.))
    assert queue.advance(0.) and queue.target_units
    text = "字" * 42
    queue.update_page(text, .1)
    relaxed = queue.hold(.5)
    queue.append(entry(2, 1.))
    assert relaxed > queue.hold(1.2) > queue.hold(1.8) >= reading_units(text) / MAX_READING_RATE
    assert not queue.advance(2.8)
    queue.append(entry(3, 3.))
    assert queue.advance(3.).index == 2 and not queue.target_units
    assert queue.advance(7.).index == 3 and not queue.target_units
    queue.append(entry(4, 11., latency=6.))
    assert queue.advance(11.).index == 4 and not queue.target_units
    queue.append(entry(5, 15.))
    assert queue.advance(15., incoming=True).index == 5 and not queue.target_units
    assert not queue.skipped
