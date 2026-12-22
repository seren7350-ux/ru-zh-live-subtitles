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


def test_page_pattern_detects_reflow_at_equal_page_count(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "benchmarks"))
    from classroom_latency import page_pattern

    first = dict(cue=1, page=1, count=2, rows=2, chars=26, at=2.0)
    last = dict(first, page=2, rows=1, chars=7, at=4.5)
    reference = page_pattern([first, last])
    assert reference and page_pattern([dict(first, at=2.25), last]) == reference
    assert page_pattern([dict(first, chars=24), dict(last, chars=9)]) != reference
    assert page_pattern([first, dict(last, rows=2)]) != reference
    assert page_pattern([]) is None and page_pattern([dict(cue=1, at=2.)]) is None


def test_archive_checks_worker_events_after_display_buffer_eviction(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "benchmarks"))
    from check_classroom_release import archive_matches
    from live_subtitles.subtitles import SrtSession

    expected = [(1, 0., 1.0005, "Один", "一"), (3, 3., 5., "Три", "三")]
    assert archive_matches(tmp_path, expected) == (False, 0)
    srt = SrtSession.create(tmp_path)
    for event in expected:
        srt.append(*event)
    assert archive_matches(tmp_path, expected) == (True, 2)
    for last in ((3, 3., 5., "Три", "一"), (3, 3., 5.1, "Три", "三"), (1, 3., 5., "Три", "三")):
        assert archive_matches(tmp_path, [expected[0], last]) == (False, 2)
    assert archive_matches(tmp_path, expected[:1]) == (False, 2)


def test_overrun_reconciles_each_independent_loss_counter(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "benchmarks"))
    from check_classroom_release import loss_counts

    capture = dict(dropped_blocks=3, sequence_gaps=2, detected_segments=25, empty_transcripts=7)
    mt = dict(enqueued_segments=24, successful_segments=15, failed_segments=2, skipped_segments=3,
              abandoned_segments=4)
    gui = dict(confirmed_sources=24, received_translations=14, displayed_subtitles=9,
               manual_interrupted_displays=2, auto_interrupted_displays=0)
    losses = loss_counts(capture, mt, gui, 21, 13, {"partial_pages": [2]})
    assert losses == dict(audio_dropped=3, audio_sequence_gaps=2, asr_empty_windows=7, source_events_missing=1,
                          translation_not_queued=1, translation_skipped=3, translation_failed=2,
                          translation_abandoned=4, translation_events_missing=1, translated_not_shown=5,
                          partial_cues=1, display_interrupted=2, missing_source_srt=3, missing_bilingual_srt=1)


def test_static_page_replay_preserves_long_cues_and_bounds_deficits(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "benchmarks"))
    from replay_reading import Cue, replay
    from live_subtitles.gui.state import SubtitleEntry
    from live_subtitles.gui.reading import MAX_PENDING

    cues = [Cue(SubtitleEntry(i, "Да.", "这是一个长句。" * 10, i * .1, None, None), i, .1)
            for i in range(1, 38)]
    trial = replay(cues, "shipping", 10)
    assert trial["pending_peak"] == MAX_PENDING
    assert trial["skipped"] > 0 and trial["shown"] + trial["skipped"] == len(cues)
    assert trial["pages"] > trial["shown"] and trial["full_budget_pct"] == 100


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
                  replay_tree_cpu_seconds=.2, caption_options=dict(layout="double"), display_audit={},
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
    assert data["replay_wav_verified"] is None and data["first_page_layout"] is None
    assert data["delays"]["words"]["translation"]["median"] == 1.05
    assert data["delays"]["sentences"]["translation"]["median"] == .75
    assert data["sentence_last_page"]["median"] == .75
    assert data["shortest_hold"] is None and data["shortest_page_hold"] is None
    assert "target_checks" not in data and "savvateev" not in data["delays"]["words"]
    with pytest.raises(FileExistsError):
        latency.main()
    sf.write(wav, np.zeros(16000, dtype=np.float32), 16000)
    with pytest.raises(ValueError, match="full 16 kHz"):
        latency.main()
    report.update(wav_sha256=summary["wav_sha256"], first_page_layout={"tk_dpi": 144})
    (tmp_path / "report.json").write_text(json.dumps(report), "utf8")
    verified, _ = latency.measure(tmp_path, [("Мой", .4), ("ответ.", 1.)], fixed_sample=False,
                                  wav_sha256=summary["wav_sha256"])
    assert verified["replay_wav_verified"] and verified["first_page_layout"] == {"tk_dpi": 144}
    sf.write(wav, np.ones(32000, dtype=np.float32), 16000)
    with pytest.raises(ValueError, match="WAV differs"):
        latency.main()
    for bad in ([], [("Мой", 2.1)], [("Мой", .7), ("ответ.", .1)], [("Мой", float("nan"))]):
        with pytest.raises(ValueError, match="clock"):
            latency.measure(tmp_path, bad, fixed_sample=False)
    with pytest.raises(ValueError, match="transcript"):
        latency.measure(tmp_path, [("Другой", .4), ("ответ.", 1.)], fixed_sample=False)
