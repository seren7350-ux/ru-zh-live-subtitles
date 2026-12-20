"""The release check must catch damage even if both SRTs have the same defect."""
import json
from pathlib import Path


def test_reading_replay_finishes_without_expiring_last_cue(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "benchmarks"))
    from replay_reading import Cue, Trial, replay
    from live_subtitles.gui.state import SubtitleEntry

    advance = Trial.advance

    def bounded_advance(queue, now):
        assert now < 130, "Replay continued waiting for a retained cue to disappear"
        return advance(queue, now)

    monkeypatch.setattr(Trial, "advance", bounded_advance)
    cues = [Cue(SubtitleEntry(i, "Да.", "是。", t, None, None), t, 1.)
            for i, t in enumerate((0., 120., 120.5), 1)]
    single = replay(cues[:1], "shipping", 30)
    assert single["shown"] == 1 and single["full_budget_pct"] == 100
    result = replay(cues, "shipping", 30)
    assert result["shown"] == 3 and result["short_over_10s"] == 1
    assert result["full_budget_pct"] == 100
    # The historical immediate control must still omit the reading floor.
    quick = Trial("immediate")
    quick.pending.extend(SubtitleEntry(i, "Да.", "是。", 0., None, None) for i in (1, 2))
    assert quick.advance(0.).index == 1
    assert quick.advance(.05).index == 2


def test_paired_replay_checks_timing_and_compares_last_translation(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "benchmarks"))
    from check_classroom_release import audit

    run = tmp_path / "run"
    (run / "russian").mkdir(parents=True)
    source = run / "russian" / "session.srt"
    bilingual = run / "session.srt"
    previous = tmp_path / "previous.srt"
    report = dict(
        seconds=8, exitcode=0, gui_exit=0, errors=[], resources=[],
        capture=dict(audio_seconds=8, captured_blocks=250, processed_blocks=250, dropped_blocks=0,
                     sequence_gaps=0, detected_segments=2, worker_exited=True, microphone_closed=True),
        subtitles=dict(successful_segments=2, skipped_segments=0, failed_segments=0, queue_final_depth=0,
                       worker_exited=True),
        gui=dict(confirmed_sources=2, displayed_subtitles=2, preview_updates=1, events_enqueued=6,
                 events_dequeued=6, event_queue_overflows=0, event_queue_final_depth=0),
    )
    (run / "report.json").write_text(json.dumps(report), "utf8")

    def write_pair(end, translation="二"):
        for path in (source, bilingual):
            one, two = ("\n一", "\n" + translation) if path == bilingual else ("", "")
            path.write_text(f"1\n00:00:00,000 --> 00:00:02,000\nОдин{one}\n\n"
                            f"2\n00:00:03,000 --> {end}\nДва{two}\n\n", "utf8")

    write_pair("00:00:08,000")
    previous.write_bytes(bilingual.read_bytes())
    assert audit(run, previous)["passed"]
    write_pair("00:00:08,000", "错")
    assert not audit(run, previous)["passed"]
    write_pair("00:00:08,000", "  ")
    assert not audit(run)["passed"]
    for end in ("missing", "00:00:02,999", "00:00:08,001"):
        write_pair(end)
        assert not audit(run)["passed"]

    # A fast first paint alone cannot pass the release gate.
    write_pair("00:00:08,000")
    report["gui"].update(auto_skipped_displays=0, manual_skipped_displays=0, page_turns=1,
                         auto_interrupted_displays=0, manual_interrupted_displays=0, alignment_mismatches=0)
    report.update(
        display_audit=dict(archived_count=2, history_complete=True, skipped=[], skipped_fraction=0.,
                           partial_pages=[], alignment_mismatches=[]),
        caption_options=dict(long_text="pages", layout="double", min_hold=1.5),
        chinese_paints=[{"provisional": False}] * 2,
        page_paints=[dict(at=t, moving=False, rows=1) for t in (1., 2.5, 4.)],
    )

    def check():
        (run / "report.json").write_text(json.dumps(report), "utf8")
        return audit(run)["passed"]

    assert check()
    report["caption_options"].update(mode="study")
    assert not check()
    report["display_audit"]["alignment_checked"] = 1
    assert not check()
    report["display_audit"]["alignment_checked"] = 2
    assert check()
    for key in ("history_complete", "archived_count"):
        saved_field = report["display_audit"].pop(key)
        assert not check()
        report["display_audit"][key] = saved_field
    for obj, key, damaged in (
        (report["display_audit"], "history_complete", False),
        (report["display_audit"], "skipped", [1]),
        (report["display_audit"], "partial_pages", [2]),
        (report["display_audit"], "alignment_mismatches", [2]),
        (report["gui"], "manual_skipped_displays", 1),
        (report["gui"], "auto_interrupted_displays", 1),
        (report["chinese_paints"][0], "provisional", True),
        (report["page_paints"][1], "moving", True),
        (report["page_paints"][1], "at", 2.3),
        (report["page_paints"][1], "rows", 3),
    ):
        saved = obj[key]
        obj[key] = damaged
        assert not check()
        obj[key] = saved
    assert check()


def test_caption_targets_use_raw_time_and_require_the_reference_sample(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "benchmarks"))
    from classroom_latency import caption_targets

    samples = dict(sentences=[1.] * 18 + [3.5] * 17, words=[3.5] * 230 + [7.] * 226)
    assert all(caption_targets(samples, [1.5] * 8).values())
    assert not caption_targets(samples, [1.50001] * 8)["ready_to_paint_p95"]
    assert not all(caption_targets(samples, []).values())
    samples["sentences"].pop()
    assert not caption_targets(samples, [1.] * 8)["reference_sample"]


def test_manual_jump_exercise_requires_frozen_frames_and_continued_archiving(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "benchmarks"))
    from replay_caption_controls import check_run

    def snapshot(cue, saved, paused=True):
        return dict(worker=1, frame=(cue, 0), cue=cue, saved=saved, history=saved,
                    latest=saved, pending=saved-cue, paused=paused)

    samples = dict(first=snapshot(1, 1), resume=snapshot(1, 3), next=snapshot(2, 3, False),
                   second=snapshot(4, 4), jump=snapshot(4, 7), latest=snapshot(7, 7, False))
    replay = dict(translation_model_loads=1, stop_reason="end of recorded lecture",
                  display_audit=dict(skipped=[5, 6], partial_pages=[], alignment_checked=9),
                  gui=dict(auto_skipped_displays=0, manual_skipped_displays=2, displayed_subtitles=9))
    audited = dict(sources=11, bilingual=11, checks=dict(all_translations=False, no_display_skips=False,
                                                        alignment_checked=False, archived=True))
    assert check_run(replay, audited, samples, True)
    for step, key, bad in (("resume", "frame", (1, 20)), ("jump", "saved", 4), ("latest", "worker", 2),
                           ("latest", "pending", 1), ("latest", "cue", 6), ("next", "cue", 3)):
        broken = {**samples, step: {**samples[step], key: bad}}
        assert not check_run(replay, audited, broken, True)
    audited["checks"]["archived"] = False
    assert not check_run(replay, audited, samples, True)


def test_overrun_exercise_reconciles_display_counts_and_rejects_unrelated_failures(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "benchmarks"))
    from replay_caption_controls import check_run

    report = dict(translation_model_loads=1, stop_reason="end of recorded lecture", caption_options=dict(min_hold=4.),
                  display_audit=dict(skipped=[3, 6], partial_pages=[2]),
                  gui=dict(displayed_subtitles=5, auto_skipped_displays=2, auto_interrupted_displays=1,
                           manual_skipped_displays=0, manual_interrupted_displays=0))
    audited = dict(sources=7, bilingual=7, checks=dict(all_translations=False, complete_display=False,
                                                      no_display_skips=False, static_pages=True))
    assert check_run(report, audited, {}, False)
    for key in ("displayed_subtitles", "auto_skipped_displays", "auto_interrupted_displays"):
        report["gui"][key] -= 1
        assert not check_run(report, audited, {}, False)
        report["gui"][key] += 1
    audited["checks"]["static_pages"] = False
    assert not check_run(report, audited, {}, False)


def test_independent_clock_preserves_sample_boundaries_and_excludes_fixed_targets(tmp_path, monkeypatch):
    import sys

    import numpy as np
    import pytest
    import soundfile as sf

    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "benchmarks"))
    import classroom_latency as latency

    wav, clock, result = (tmp_path / name for name in ("input.wav", "clock.jsonl", "report-out.json"))
    sf.write(wav, np.zeros(32000, dtype=np.float32), 16000)
    clock.write_text('["Мой", 0.4]\n["ответ.", 1.0]\n', encoding="utf8")
    (tmp_path / "lesson.srt").write_text("1\n00:00:00,000 --> 00:00:01,000\nМой ответ.\n我的答案。\n", "utf8")
    monkeypatch.setattr(latency, "audit", lambda _: dict(passed=True, checks={"aligned": True}))
    report = dict(seconds=2, capture=dict(processed_blocks=63), translation_device="cpu",
                  replay_tree_cpu_seconds=.2, caption_options=dict(mode="study"), display_audit={},
                  display_seconds_since_listening={"1": dict(confirmed_ready=1.2, translated_ready=1.6, translation=1.75)},
                  chinese_paints=[dict(at=1.75, cue=1, provisional=False, overflow=0)],
                  page_paints=[dict(at=1.75, cue=1)])
    (tmp_path / "report.json").write_text(json.dumps(report), "utf8")
    monkeypatch.setattr(sys, "argv", ["classroom_latency.py", "measure", str(wav), str(clock),
                                      str(tmp_path), str(result)])
    latency.main()
    summary = json.loads(result.read_text("utf8"))
    assert len(summary["word_clock_sha256"]) == 64 and "Мой" not in str(summary)
    data = summary["measurements"]
    assert data["delays"]["words"]["translation"]["median"] == 1.05
    assert data["delays"]["sentences"]["translation"]["median"] == .75
    assert data["shortest_hold"] is None and data["shortest_page_hold"] is None
    assert "target_checks" not in data and "savvateev" not in data["delays"]["words"]
    with pytest.raises(FileExistsError):
        latency.main()
    sf.write(wav, np.zeros(16000, dtype=np.float32), 16000)
    with pytest.raises(ValueError, match="recording"):
        latency.main()
    for bad in ([], [("Мой", 2.1)], [("Мой", .7), ("ответ.", .1)], [("Мой", float("nan"))]):
        with pytest.raises(ValueError, match="clock"):
            latency.measure(tmp_path, bad, fixed_sample=False)
    with pytest.raises(ValueError, match="transcript"):
        latency.measure(tmp_path, [("Другой", .4), ("ответ.", 1.)], fixed_sample=False)
