"""Original page metrics must not improve just by observing a prefix."""
import json
from pathlib import Path
from types import SimpleNamespace

import pytest


@pytest.fixture
def bench(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).parents[1] / "benchmarks"))
    import check_classroom_release
    import classroom_pacing
    import replay_gui_incident
    return SimpleNamespace(pacing=classroom_pacing, check=check_classroom_release, replay=replay_gui_incident)


def measurements():
    return {
        "min_hold": 1.5,
        "display_seconds_since_listening": {
            "1": dict(start=0, end=1, confirmed_ready=1.1, translated_ready=2., translation=2.1),
            "2": dict(start=1.5, end=4., confirmed_ready=4.5, translated_ready=8., clause=6., translation=8.1),
        },
        "subtitles": {"pretranslation_hits": 0},
        "page_paints": [dict(cue=1, at=2.1, chars=3, page=1, count=1),
                        dict(cue=2, at=8.1, chars=11, page=1, count=1)],
        "chinese_paints": [dict(cue=1, at=2.1, chars=3, provisional=False),
                           dict(cue=2, at=6., chars=7, provisional=True, clause=True,
                                matches_final=True, overflow=0, x=9., y=26.),
                           dict(cue=2, at=8.1, chars=11, provisional=False, x=9., y=2.)],
    }


def test_stage_trace_is_numeric_and_excludes_subtitle_text(bench, tmp_path):
    path = tmp_path / "stages.jsonl"
    origin = SimpleNamespace(_hits=0)
    delivered = []
    accept = bench.replay.trace_stages(origin, delivered.append, path)
    report = measurements()
    for i, t in enumerate(report["display_seconds_since_listening"].values(), 1):
        at = t["translated_ready"] - t["end"]
        lag = t["confirmed_ready"] - t["end"]
        accept(SimpleNamespace(index=i, start_seconds=t["start"], end_seconds=t["end"], succeeded=True,
                               russian_latency_seconds=lag, chinese_latency_seconds=at,
                               queue_wait_seconds=.05, processing_seconds=at - lag - .05,
                               translation_seconds=at - lag - .08, asr_seconds=.2,
                               segment_end_at=t["end"], first_clause_at=t.get("clause"),
                               clause_matches=True if i == 2 else None,
                               russian_text="NEVER_PERSIST", chinese_text="NEVER_PERSIST"))
    assert len(delivered) == 2 and "NEVER_PERSIST" not in path.read_text()
    archive = [("00:00:00,000 --> 00:00:01,000", ("Да.", "是的。")),
               ("00:00:01,500 --> 00:00:04,000", ("Лекция началась.", "讲课已经开始，请坐好。"))]
    pacing = bench.pacing
    timeline = pacing.timeline(report, archive)
    assert bench.check.stable_paints(report)
    full = pacing.summarize(timeline)
    pacing.load_stages(tmp_path, timeline, report)
    assert full == pacing.summarize(timeline)
    added = pacing.summarize_delivery(timeline, pacing.distribution)
    assert full["continuous_page_gap_s"]["max"] == 6.
    assert added["continuous_addition_gap_s"]["max"] == 3.9
    assert added["end_to_first_output_s"]["max"] == 2.
    assert added["end_to_final_output_s"]["max"] == 4.
    assert added["minimum_final_page_hold_s"] == pytest.approx(3.9)
    assert added["visible_clauses"] == added["generated_clauses"] == 1
    assert added["prefix_origin_changed"] == 0 and added["prefix_vertical_changed"] == 1
    assert added["prefix_vertical_shift_px"]["max"] == 24.
    assert added["additional_chars"]["mean"] == pytest.approx(14 / 3)
    assert added["actual_final_page_units_per_s"]["max"] == pytest.approx(3 / 3.9)
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    for field, value in [("index", 1), ("succeeded", False), ("clause_matches", False),
                         ("queue", 8.), ("processing", -1.), ("end_to_clause", 4.1)]:
        test = tmp_path / field
        test.mkdir()
        (test / path.name).write_text(json.dumps(rows[0]) + "\n" + json.dumps({**rows[1], field: value}))
        with pytest.raises(ValueError):
            pacing.load_stages(test, timeline, report)


@pytest.mark.parametrize("key, value", [
    ("chars", 0), ("chars", 11), ("overflow", 1), ("at", 8.1), ("matches_final", False),
    ("provisional", False), ("clause", False), ("cue", 1),
])
def test_corrupt_prefix_is_not_a_successful_replay(bench, key, value):
    report = measurements()
    report["chinese_paints"][1][key] = value
    assert not bench.check.stable_paints(report)


def test_prefix_cannot_consume_the_previous_pages_minimum_hold(bench):
    report = measurements()
    report["page_paints"][0]["at"] = 4.6
    assert not bench.check.stable_paints(report)


def test_prefix_clock_also_requires_a_visible_paint(bench):
    report = measurements()
    report["chinese_paints"].pop(1)
    assert not bench.check.stable_paints(report)


def test_paced_opening_is_available_only_after_the_final_translation(bench, tmp_path):
    report = measurements()
    prefix = report["chinese_paints"][1]
    prefix["paced"] = True
    timing = report["display_seconds_since_listening"]["2"]
    assert not bench.check.stable_paints(report)
    timing["clause"] = prefix["at"] = 8.02
    assert bench.check.stable_paints(report)
    cues = [dict(**times, zh=zh, pages=[dict(page, units=page["chars"])])
            for times, zh, page in zip(report["display_seconds_since_listening"].values(),
                                       ("是的。", "讲课已经开始，请坐好。"), report["page_paints"], strict=True)]
    rows = [dict(index=i, start=cue["start"], end=cue["end"], predicted=False, succeeded=True,
                 asr=.1, confirm=.4, queue=.1, processing=.5, inference=.4, end_to_ready=1.,
                 end_to_clause=None) for i, cue in enumerate(cues, 1)]
    (tmp_path / "stages.jsonl").write_text("\n".join(map(json.dumps, rows)))
    bench.pacing.load_stages(tmp_path, cues, report)
    result = bench.pacing.summarize_delivery(cues, bench.pacing.distribution)
    assert result["visible_clauses"] == result["generated_clauses"] == 0
    assert result["paced_openings"] == 1 and result["additional_chars"]["n"] == 3
    cues[1]["clause"] = 7.9
    with pytest.raises(ValueError, match="Visible prefix"):
        bench.pacing.load_stages(tmp_path, cues, report)


def test_first_page_already_visible_at_confirmation_is_counted_once(bench):
    import replay_display
    import compare_display

    report = measurements()
    report["page_paints"][1].update(chars=7, count=2)
    report["page_paints"].append(dict(cue=2, at=8.3, chars=4, page=2, count=2))
    assert list(bench.check.page_started(report)) == [2.1, 6., 8.3]
    assert bench.check.stable_paints(report)
    archive = [("00:00:00,000 --> 00:00:01,000", ("Да.", "是的。")),
               ("00:00:01,500 --> 00:00:04,000", ("Лекция началась.", "讲课已经开始，请坐好。"))]
    cues = bench.pacing.timeline(report, archive)
    for cue in cues:
        cue["stage"] = dict(end_to_clause=2. if "clause" in cue else None, confirm=.5, end_to_ready=4.,
                            predicted=False, queue=.1, processing=.5, inference=.4, asr=.1)
    cues[1]["prefix_chars"] = 7
    result = bench.pacing.summarize_delivery(cues, bench.pacing.distribution)
    assert result["minimum_final_page_hold_s"] == pytest.approx(2.3)
    assert result["additional_chars"]["n"] == 3
    changes = replay_display.recorded(cues)
    assert changes[1] == dict(cue=2, kind="retained", at=6., confirmed=8.1, end=7)
    scores = compare_display.summarize(cues, changes)
    assert scores["updates"] == 3
    assert scores["queue_s"]["mean"] == pytest.approx(.1)
    assert scores["end_last_s"]["max"] == pytest.approx(4.3)


def test_frozen_source_span_uses_last_word_not_first_fragment(bench):
    def cue(text, end, at):
        return dict(ru=text, end=end, pages=[dict(at=at)])
    before = [cue("Вот первый пример.", 6., 8.)]
    after = [cue("Вот", 1., 2.), cue("первый пример.", 6., 7.)]
    f = bench.pacing.aligned_delivery
    results = f(before, after, list)
    assert results["paired_savings_s"] == [1.] and results["matched_words"] == 3
    assert f(before, after[:1], list) is None
