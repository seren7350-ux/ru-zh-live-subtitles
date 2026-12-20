"""Exercise F9/F10 and live catch-up with the fixed 260-second classroom WAV.

The ordinary release gate must reject a skipped cue. These two exercises
intentionally cause skips and check the display, archives and workers separately.
"""
import argparse
from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory

import soundfile as sf

from check_classroom_release import audit, read_srt


def overload(runtime):
    runtime.state.captions = replace(runtime.state.captions, min_hold=4., catchup_after=2.)
    runtime.state.chinese_font_size = 56
    runtime.overlay.render()


def pause_and_jump(runtime, samples):
    """Act on rendered frames, not a fixed delay from process startup."""
    state = runtime.state
    view = runtime.overlay.subtitle_view
    action = runtime.overlay.caption_action

    def sample(key):
        offsets = [(r.origin_x, r.offset) if r else None for r in view._rows]
        samples[key] = dict(cue=state.visible_ids[1], paused=state.reading.paused,
                            latest=state.session_entries[-1].index, pending=len(state.reading.pending),
                            saved=len(read_srt(Path(state.srt_path))), history=state.session_count,
                            worker=runtime.controller._process.pid,
                            frame=(state.visible_ids, tuple(view._visible), offsets, view.page_index))

    def step():
        cue = state.visible_ids[1]
        if not samples and cue == 1:
            action("pause")
            sample("first")
        elif "first" in samples and "resume" not in samples and state.session_count >= 3:
            sample("resume")
            action("pause")
        elif "resume" in samples and "next" not in samples and cue == 2:
            sample("next")
        elif "next" in samples and "second" not in samples and cue == 4:
            action("pause")
            sample("second")
        elif "second" in samples and "jump" not in samples and state.session_count >= 7:
            sample("jump")
            action("latest")
        elif "jump" in samples and cue >= 7:
            sample("latest")
            return
        runtime.root.after(50, step)

    runtime.root.after(50, step)
    # Don't leave the reader paused if unexpected recognition prevented a step.
    runtime.root.after(45000, lambda: action("pause") if state.reading.paused else None)


def check_pause(samples):
    if set(samples) != {"first", "resume", "next", "second", "jump", "latest"}:
        return False
    for start, end in (("first", "resume"), ("second", "jump")):
        a, b = samples[start], samples[end]
        if not (a["paused"] and b["paused"] and a["frame"] == b["frame"]
                and a["saved"] < b["saved"] == b["history"] and a["pending"] < b["pending"]):
            return False
    return (len({s["worker"] for s in samples.values()}) == 1
            and not samples["next"]["paused"] and samples["next"]["cue"] == samples["first"]["cue"] + 1
            and not samples["latest"]["paused"] and samples["latest"]["cue"] == samples["jump"]["latest"]
            and samples["latest"]["pending"] == 0)


def check_run(report, audited, samples, pause):
    display, gui = report["display_audit"], report["gui"]
    missing = len(display["skipped"])
    partial = len(display["partial_pages"])
    # Leave the ordinary gate intact. Only its exact expected failures qualify.
    rejected = {name for name, passed in audited["checks"].items() if not passed}
    expected = {"all_translations", "no_display_skips"}
    if pause:
        expected.add("alignment_checked")
        exercised = (check_pause(samples) and not partial and not gui["auto_skipped_displays"]
                     and display["alignment_checked"] == gui["displayed_subtitles"]
                     and missing == gui["manual_skipped_displays"])
    else:
        if partial:
            expected.add("complete_display")
        exercised = (report["caption_options"]["min_hold"] == 4. and not gui["manual_skipped_displays"]
                     and not gui["manual_interrupted_displays"] and missing == gui["auto_skipped_displays"]
                     and partial == gui["auto_interrupted_displays"])
    return (exercised and rejected == expected and missing > 0 and report["translation_model_loads"] == 1
            and audited["sources"] == audited["bilingual"] == gui["displayed_subtitles"] + missing
            and report["stop_reason"] == "end of recorded lecture")


def main():
    from replay_gui_incident import main as replay

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exercise", choices=("pause", "overrun"))
    for key in ("wav", "vad", "out"):
        parser.add_argument(key, type=Path)
    args = parser.parse_args()
    pause = args.exercise == "pause"
    samples = {}
    seconds = 46 if pause else 68
    options = ["--caption-mode", "study"] if pause else ["--width", "460", "--height", "348"]
    hook = (lambda runtime: pause_and_jump(runtime, samples)) if pause else overload
    with TemporaryDirectory() as temp:
        start = 0 if pause else 192 * 16000
        pcm, rate = sf.read(args.wav, dtype="float32", start=start, frames=seconds * 16000)
        if rate != 16000 or pcm.shape != (seconds * 16000,):
            parser.error("Expected the 16 kHz mono classroom sample")
        clip = Path(temp) / "clip.wav"
        sf.write(clip, pcm, rate, subtype="FLOAT")
        code = replay([str(clip), str(args.vad), str(args.out), "--seconds", str(seconds),
                       "--resources", *options], on_listening=hook)
    raw = json.loads((args.out / "report.json").read_text("utf8"))
    audited = audit(args.out)
    passed = code == 1 and check_run(raw, audited, samples, pause)
    # The frames are only compared in memory. No duplicate transcript in the log.
    for sample in samples.values():
        sample.pop("frame")
    result = dict(exercise=args.exercise, passed=passed, samples=samples,
                  display=raw["display_audit"], full_gate=audited["checks"])
    (args.out / "exercise.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf8")
    print(args.exercise, "PASS" if passed else "FAIL", result["display"])
    return int(not passed)


if __name__ == "__main__":
    raise SystemExit(main())
