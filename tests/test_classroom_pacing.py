"""The pacing benchmark measures actual page changes and exact source/target agreement."""
from copy import deepcopy
from pathlib import Path
import subprocess
import sys

import pytest


@pytest.mark.skipif(sys.platform != "win32", reason="Windows replay desktop")
def test_replay_maps_tk_on_a_separate_desktop():
    # A thread cannot move between desktops once it has created windows.
    # Exercise the real Win32 calls in a disposable process, outside pytest.
    probe = """
import ctypes
import sys
sys.path[:0] = ["src", "benchmarks"]
from replay_gui_incident import _isolate_cli_desktop
from live_subtitles.gui.win32 import bind

desktop = bind(ctypes.windll.user32, "GetThreadDesktop", ctypes.c_void_p, ctypes.c_ulong)
thread = ctypes.windll.kernel32.GetCurrentThreadId()
original = desktop(thread)
_isolate_cli_desktop()
assert original and desktop(thread) and desktop(thread) != original
import tkinter
root = tkinter.Tk()
root.update()
assert root.winfo_ismapped()
root.destroy()
"""
    subprocess.run([sys.executable, "-c", probe], check=True, timeout=30,
                   cwd=Path(__file__).resolve().parents[1])


@pytest.fixture
def pacing(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "benchmarks"))
    import classroom_pacing
    return classroom_pacing


def frames():
    def cue(start, at):
        return dict(start=start, end=start + 1, confirmed_ready=start + 1.1,
                    translated_ready=start + 1.5, translation=at)

    report = dict(
        display_seconds_since_listening={"1": cue(0, 2), "2": cue(2, 5.5), "3": cue(10, 12)},
        page_paints=[dict(cue=1, page=1, count=2, at=2, chars=4),
                     dict(cue=1, page=2, count=2, at=3.5, chars=3),
                     dict(cue=2, page=1, count=1, at=5.5, chars=2),
                     dict(cue=3, page=1, count=1, at=12, chars=2)],
    )
    archive = [("00:00:00,000 --> 00:00:01,000", ("SQL.", "SQL，可以用")),
               ("00:00:02,000 --> 00:00:03,000", ("Да.", "对。")),
               ("00:00:10,000 --> 00:00:11,000", ("Нет.", "不。"))]
    return report, archive


def test_every_real_turn_counts_but_a_pause_is_not_continuous_speech(pacing):
    rows = pacing.timeline(*frames())
    metrics = pacing.summarize(rows)
    assert metrics["characters"] == 11 and metrics["small_final_pages"] == 1
    assert metrics["all_page_gap_s"]["max"] == 6.5
    assert metrics["continuous_page_gap_s"]["n"] == 2
    assert metrics["continuous_page_gap_s"]["max"] == 2
    assert metrics["continuous_cue_gap_s"]["max"] == 3.5
    assert metrics["continuous_ready_gap_s"]["max"] == 2
    assert metrics["reading_units_per_s"]["max"] == pytest.approx(2.5 / 1.5)
    assert metrics["ready_to_first_s"]["max"] == 2
    assert metrics["end_to_last_s"]["max"] == 2.5
    assert metrics["adjacent_change"]["mean"] == 1
    assert pacing.summarize(rows[-1:])["characters_per_s"] is None
    assert pacing.summarize([])["pages"] == 0

    changed = deepcopy(rows)
    changed[-1]["zh"] = "否。"
    agreement = pacing.content(rows, changed)
    assert agreement["same_word_stream"] and agreement["same_bilingual"] == 2
    changed[-1]["ru"] = "Да."
    assert not pacing.content(rows, changed)["same_word_stream"]


@pytest.mark.parametrize("field,value", [("page", 2), ("chars", 2), ("count", 1), ("at", 2.1), ("cue", 3)])
def test_pacing_rejects_inconsistent_page_telemetry(pacing, field, value):
    report, archive = frames()
    report["page_paints"][0][field] = value
    with pytest.raises(ValueError):
        pacing.timeline(report, archive)


def test_pacing_binds_the_recording_viewport_and_actual_backend(pacing):
    r = dict(wav_sha256="b"*64, seconds=120, viewport=[760, 260], first_page_layout={"tk_dpi": 144.},
             caption_options={"layout": "double"}, min_hold=1.5, show_russian=False, stall_after=None,
             kill_after=None, translation_device="cpu", translation_backends=[dict(device="cpu", gpu_layers=0)])
    baseline = pacing.conditions(r)
    assert pacing.conditions(dict(r, wav_sha256="a"*64)) != baseline
    assert pacing.conditions(dict(r, first_page_layout={"tk_dpi": 96.})) != baseline
    initial = {"at": 1., "layout": r["first_page_layout"]}
    assert pacing.conditions(dict(r, page_layouts=[initial])) == baseline
    resized = {"at": 61., "layout": {"tk_dpi": 144., "canvas_px": [960, 210]}}
    with pytest.raises(ValueError, match="layout changed"):
        pacing.conditions(dict(r, page_layouts=[initial, resized, initial]))
    r["translation_backends"].append(dict(device="Vulkan0", gpu_layers=33))
    with pytest.raises(ValueError):
        pacing.conditions(r)
