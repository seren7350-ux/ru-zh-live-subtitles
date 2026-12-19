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
