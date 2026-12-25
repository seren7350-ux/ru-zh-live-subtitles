"""Replay audited GUI events on the Windows display layer, with no audio or model.

Point PYTHONPATH at the release under test. Only poll time is virtual. The
renderer, fonts, queue, prefix admission, event ordering and turns are real.
Keep traces and optional verification archives local to the recording.
"""
from __future__ import annotations

import argparse
from collections import deque
import hashlib
import json
from math import ceil
from pathlib import Path

from check_classroom_release import audit, read_srt
from classroom_pacing import timeline
from stream_stages import load_stages
from live_subtitles import __version__
from live_subtitles.caption_options import CaptionOptions
from live_subtitles.gui.app import GuiRuntime
from live_subtitles.gui.controller import DemoOverlayController
from live_subtitles.gui.events import ChineseClause, ListeningEvent, RussianConfirmed, StoppedEvent, SubtitleEvent
from live_subtitles.gui.reading import MIN_HOLD, reading_units
from live_subtitles.gui.state import SubtitleViewState
from live_subtitles.subtitles import CaptionArchive
from live_subtitles.translation.streaming import first_clause


LAYOUTS = {
    "wide": (2048, 185, "double", False),
    "wide-single": (2048, 185, "single", False),
    "narrow": (760, 260, "double", False),
    "narrow-single": (760, 260, "single", False),
    "bilingual": (760, 260, "double", True),
    "minimum": (520, 260, "single", False),
}


def load(directory):
    if not audit(directory)["passed"]:
        raise ValueError("Original replay did not pass archive and display checks")
    report = json.loads((directory / "report.json").read_text("utf8"))
    cues = timeline(report, read_srt(next(directory.glob("*.srt"))))
    load_stages(directory, cues, report)
    return report, cues


def clause_time(cue):
    stage = cue["stage"]
    return cue["confirmed_ready"] + (stage["end_to_clause"] - stage["confirm"])


def events(cues):
    """Prepare the input tape. No output page or future event goes to the GUI."""
    tape = [ListeningEvent("replay", 0.)]
    for i, cue in enumerate(cues, 1):
        stage = cue["stage"]
        ru, zh = cue["ru"], cue["zh"]
        start, end = cue["start"], cue["end"]
        confirmed, ready = cue["confirmed_ready"], cue["translated_ready"]
        tape.append(RussianConfirmed(i, ru, start, end, confirmed))
        if stage["end_to_clause"] is not None:
            # Prefix timestamps are relative to the worker's audio clock.
            # Anchor to the confirmation event, not the eventual GUI paint.
            at = clause_time(cue)
            # Reconstruct even rejected clauses. Later punctuation can make
            # first_clause(full_text) empty, so only grow through the first hit.
            part = next((s for n in range(1, len(zh) + 1) if (s := first_clause(zh[:n]))), "")
            if (not part or not confirmed <= at <= ready
                    or not cue.get("paced") and len(part) != cue.get("prefix_chars", len(part))):
                raise ValueError(f"Cannot reconstruct prefix for cue {i}")
            tape.append(ChineseClause(i, part, at))
        tape.append(SubtitleEvent(i, ru, zh, end - start, stage["confirm"], stage["end_to_ready"],
                                  ready, start, end))
    return sorted(tape, key=lambda event: event.created_at)


def fingerprint(tape):
    """Bind local traces to the exact text, order, source times and arrival times."""
    rows = [(type(event).__name__, vars(event)) for event in tape]
    return hashlib.sha256(json.dumps(rows, sort_keys=True, allow_nan=False).encode()).hexdigest()


def recorded(cues):
    """Convert actual v1.4.0 paints to the same visible-addition convention."""
    result = []
    for i, cue in enumerate(cues, 1):
        end = 0
        if "clause" in cue:
            result.append(dict(cue=i, at=cue["clause"], end=cue["prefix_chars"],
                               kind="opening" if cue.get("paced") else "clause"))
        for page in cue["pages"]:
            end += page["chars"]
            if end == cue.get("prefix_chars"):
                result[-1].update(kind="retained", confirmed=page["at"])
                continue
            result.append(dict(cue=i, at=page["at"], end=end, kind="page"))
    return result


def replay(root, cues, layout, poll_ms=20, archive=None):
    width, height, mode, bilingual = LAYOUTS[layout]
    tick = 0
    controller = DemoOverlayController()
    state = SubtitleViewState(show_russian=bilingual, captions=CaptionOptions(layout=mode))
    gui = GuiRuntime(root, state, controller, ui_poll_ms=poll_ms, clock=lambda: tick * poll_ms / 1000)
    gui.archive = archive
    root.update()
    root.geometry(f"{width}x{height}+0+0")
    root.update()
    view = gui.overlay.subtitle_view
    geometry = dict(canvas=list(view._size), dpi=round(root.winfo_fpixels("1i"), 2),
                    font=view.effective_chinese_font_size, mode=mode, russian=bilingual)
    queue = state.reading
    tape = deque((ceil(e.created_at * 1000 / poll_ms), e) for e in events(cues))
    deadline = tape[-1][0] + 240_000 // poll_ms
    changes = []
    last = None
    previous_lines = ()
    offset = index = 0
    while tape or queue.pending or view.has_next_page or getattr(view, "growing", False):
        if not queue.pending and not view.has_next_page and not getattr(view, "growing", False):
            tick = max(tick, tape[0][0])
        if tick > deadline:
            raise ValueError("Display queue did not drain")
        while tape and tape[0][0] <= tick:
            if not controller.events.put(tape.popleft()[1]):
                raise ValueError("Input queue overflow")
        gui._consume_events()
        now = gui.clock()
        tick += 1
        source, current = view.rendered_ids
        if not current:
            if changes:
                raise ValueError("Unexpected blank")
            continue
        key = current, view.page_index, view.page_text
        if key == last:
            if not queue.leading and changes[-1]["kind"] == "clause":
                # The continuation starts on page two. No new visible text.
                changes[-1]["kind"] = "retained"
                changes[-1]["confirmed"] = now
                changes[-1]["confirmed_positions"] = [
                    (row.origin_x, row.origin_y) for row in view._rows[1:] if row]
            continue
        if current != index:
            if current != index + 1 or index and offset != len(cues[index - 1]["zh"]):
                raise ValueError(f"Incomplete or out-of-order cue before {current}")
            offset, index = 0, current
        cue = cues[index - 1]
        if (source != (index if bilingual else 0) or state.visible_entry.russian_text != cue["ru"]
                or view._texts[0] != (cue["ru"] if bilingual else "") or view.chinese_overflow):
            raise ValueError(f"Pairing or overflow at cue {index}")
        visible = "".join(line for n, line in enumerate(view._visible[1:], 1) if view._rows[n])
        if not visible or visible != view.page_text or len(view.page_lines) > (2 if mode == "double" else 1):
            raise ValueError(f"Missing row at cue {index}")
        start = view._pages[view.page_index].start
        end = start + len(visible)
        if (not start <= offset < end or cue["zh"][start:end] != visible
                or offset > start and (not last or last[1] != view.page_index)):
            raise ValueError(f"Text lost, revised or repeated at cue {index}")
        if last and changes[-1]["kind"] == "page" and now - changes[-1]["at"] < MIN_HOLD - 1e-6:
            raise ValueError(f"Truncated reading time at cue {index}")
        kind = "clause" if queue.leading else "opening" if getattr(view, "growing", False) else "page"
        if kind == "page" and offset > start:
            first = changes[-1]
            if (first["kind"] not in ("opening", "clause")
                    or not all(continued.startswith(head) for continued, head in
                               zip(view.page_lines, previous_lines)) or len(view.page_lines) < len(previous_lines)):
                raise ValueError(f"Reflow while appending to cue {index}")
        previous_lines = view.page_lines
        positions = [(line.origin_x, line.origin_y) for line in view._rows[1:] if line]
        changes.append(dict(cue=index, at=now, end=end, kind=kind, positions=positions,
                            rows=list(map(len, view.page_lines))))
        last, offset = key, end
    metrics = controller.metrics
    if (queue.skipped or queue.leading or index != len(cues) or offset != len(cues[-1]["zh"])
            or metrics.displayed_subtitles != index or metrics.received_translations != index
            or metrics.alignment_mismatches or metrics.pending_displays):
        raise ValueError("Incomplete replay")
    tick += 60_000 // poll_ms
    controller.events.put(StoppedEvent("replay complete", gui.clock()))
    gui._consume_events()
    if (view.rendered_ids[1], view.page_index, view.page_text) != last or not view.page_text:
        raise ValueError("Final page did not persist")
    return dict(geometry=geometry, peak=metrics.display_queue_high_watermark, paints=changes)


def verify_archive(directory, archive):
    original, = directory.glob("*.srt")
    if (not archive.bilingual or not archive.source or archive.bilingual.path.read_bytes() != original.read_bytes()
            or archive.source.path.read_bytes() != (directory / "russian" / original.name).read_bytes()):
        raise ValueError("SRT differs from original worker output")


def main():
    import tkinter as tk
    from live_subtitles.gui.dpi import configure_dpi
    from replay_gui_incident import _isolate_cli_desktop

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--layouts", choices=LAYOUTS, nargs="+", default=list(LAYOUTS))
    parser.add_argument("--poll-ms", type=int, choices=range(20, 251), metavar="MS", default=20)
    parser.add_argument("--verify-srt", action="store_true", help="Write and byte-compare both files on first run")
    args = parser.parse_args()
    _isolate_cli_desktop()
    configure_dpi()
    report, cues = load(args.directory)
    inputs = events(cues)
    args.out.mkdir(parents=True, exist_ok=False)
    data = dict(version=__version__, reference=report["version"], poll_ms=args.poll_ms, tape=fingerprint(inputs),
                seconds=report["seconds"], cues=len(cues), units=sum(reading_units(c["zh"]) for c in cues),
                generated=sum(isinstance(e, ChineseClause) for e in inputs), recorded=recorded(cues))
    for n, layout in enumerate(args.layouts):
        root = tk.Tk()
        root.tk.call("tk", "scaling", 96 / 72)
        archive = None
        if not n and args.verify_srt:
            archive = CaptionArchive(args.out / "archive", lambda _: None)
        try:
            data[layout] = replay(root, cues, layout, args.poll_ms, archive)
            if archive:
                verify_archive(args.directory, archive)
                data["verified_srt"] = True
            print(__version__, layout, data[layout]["geometry"], len(data[layout]["paints"]), flush=True)
        finally:
            root.destroy()
    with (args.out / "display.json").open("x", encoding="utf8") as out:
        json.dump(data, out, allow_nan=False)


if __name__ == "__main__":
    main()
