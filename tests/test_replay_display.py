"""The comparison must react only to past input and newly exposed characters."""
from copy import deepcopy
from pathlib import Path

import pytest


@pytest.fixture
def replay(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).parents[1] / "benchmarks"))
    import compare_display
    return compare_display


def cue():
    return dict(ru="Начинается занятие.", zh="讲课已经开始，请坐好。",
                start=1., end=3., confirmed_ready=3.6, translated_ready=5.,
                stage=dict(confirm=.5, end_to_ready=1.9, end_to_clause=1.25),
                clause=4.4, prefix_chars=7, pages=[dict(at=5.1, chars=11)])


def test_reconstruct_rejected_prefix_without_exposing_future_text(replay):
    from live_subtitles.gui.events import ChineseClause, SubtitleEvent
    item = cue()
    item.pop("clause")
    item.pop("prefix_chars")
    item["zh"] += "（见下图）"
    tape = replay.events([item])
    prefix, final = tape[-2:]
    assert isinstance(prefix, ChineseClause) and isinstance(final, SubtitleEvent)
    assert prefix.text == "讲课已经开始，" and final.chinese_text == item["zh"]
    assert prefix.created_at == pytest.approx(4.35)
    assert final.created_at == 5.
    for key, value in (("translated_ready", 5.2), ("start", 1.2), ("zh", item["zh"] + "。")):
        assert replay.fingerprint(replay.events([{**item, key: value}])) != replay.fingerprint(tape)
    item["stage"]["end_to_clause"] = 3.
    with pytest.raises(ValueError, match="reconstruct"):
        replay.events([item])


def test_prefix_counts_only_its_own_arrival_and_never_creates_negative_queue_time(replay):
    inputs = [cue()]
    scores = replay.summarize(inputs, replay.recorded(inputs))
    assert scores["updates"] == 2 and scores["prefixes"] == 1
    assert scores["units"]["mean"] == 5.5
    assert scores["end_first_s"]["mean"] == pytest.approx(1.4)
    assert scores["end_last_s"]["mean"] == pytest.approx(2.1)
    assert scores["ready_first_s"]["mean"] == pytest.approx(.05)
    assert scores["queue_s"]["mean"] == pytest.approx(.1)
    assert scores["elapsed_s"] == pytest.approx(dict(possible_pause=0, upstream=.6,
                                                      unshown_clause=0, display=.1))


def test_only_the_uncovered_portion_of_the_source_gap_counts_as_a_possible_pause(replay):
    item = cue()
    before = dict(end=-1.)
    # Source interval [-1,1], candidate 4.35, final 5.0, display 5.1.
    gap = replay.attribute_gap(.2, 5.1, before, item, 5., False)
    assert gap == pytest.approx((.8, 3.35, .65, .1))
    assert sum(gap) == pytest.approx(4.9)
    assert replay.attribute_gap(4.9, 5.1, before, item, 5., False) == pytest.approx((0, 0, .1, .1))
    assert replay.attribute_gap(5.1, 6.9, before, item, 5., True) == pytest.approx((0, 0, 0, 1.8))
    assert replay.bursts([6., 1.5, 2., 1.8, None, 10., 1.8, 2.]) == 2
    assert not replay.bursts([10., 1., None, 1.])


def test_compare_rejects_mismatches_in_tape_clock_actual_paints_or_layout(replay):
    inputs = [cue()]
    trace = dict(tape=replay.fingerprint(replay.events(inputs)), recorded=replay.recorded(inputs),
                 poll_ms=20, cues=1, units=11, generated=1,
                 wide=dict(geometry=dict(width=2048), peak=1, paints=replay.recorded(inputs)))
    assert replay.compare(inputs, trace, trace)["wide"]["after"]["updates"] == 2
    for key in ("tape", "recorded", "poll_ms", "cues"):
        with pytest.raises(ValueError, match="Different"):
            replay.compare(inputs, trace, {**trace, key: None})
    different = deepcopy(trace)
    different["wide"]["geometry"]["width"] = 740
    with pytest.raises(ValueError, match="Geometry"):
        replay.compare(inputs, trace, different)


def test_comparison_rejects_revisions_missing_pages_time_travel_and_early_turns(replay):
    inputs = [cue()]
    first, last = replay.recorded(inputs)
    for paints in ([first], [first, first], [last, first], [first, dict(last, at=4.8)],
                   [dict(first, kind="opening"), last], [dict(last, end=4), dict(last, at=6.)]):
        with pytest.raises(ValueError):
            replay.summarize(inputs, paints)
    item = dict(cue(), zh="字" * 50)
    with pytest.raises(ValueError, match="reading time"):
        replay.summarize([item], [dict(last, end=40), dict(last, at=6.7, end=50)])
