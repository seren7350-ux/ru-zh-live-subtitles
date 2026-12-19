"""Replay a recorded delivery timeline with a virtual 50 ms clock and real Tk font metrics."""
import argparse
import json
import re
import tkinter as tk
from datetime import datetime
from pathlib import Path

import numpy as np

from live_subtitles.gui.dpi import configure_dpi
from live_subtitles.gui.reading import reading_seconds, reading_units
from live_subtitles.gui.single_line import SingleLineSubtitleView
from live_subtitles.gui.state import SubtitleEntry, SubtitleViewState


def trace(srt, log):
    blocks = srt.read_text("utf-8-sig").strip().split("\n\n")
    finished = []
    for line in log.read_text("utf8").splitlines():
        if m := re.search(r"Translation stage finished; segment=(\d+);", line):
            assert int(m[1]) == len(finished) + 1
            finished.append(datetime.fromisoformat(line[:23].replace(",", ".")))
    for t, block in zip(finished, blocks, strict=True):
        number, _, ru, zh = block.splitlines()
        yield SubtitleEntry(int(number), ru, zh, (t - finished[0]).total_seconds(), None, None)


def run(entries):
    if not entries:
        raise ValueError("Replay requires at least one translated cue.")
    configure_dpi()
    root = tk.Tk()
    root.geometry("760x160+-16000+100")
    now = 0.
    view = SingleLineSubtitleView(root, tk_module=tk, clock=lambda: now)
    view.container.pack(fill="both", expand=True)
    root.update()
    state = SubtitleViewState()
    q = state.reading
    ready = getattr(view, "chinese_finished", lambda: True)  # Also run unchanged on 0.7.
    delays, speeds, tails, exposure = [], [], [], []
    pos = wide = peak = previous = 0
    reached = None
    last = None
    while True:
        while pos < len(entries) and entries[pos].received_at <= now:
            assert state.add_subtitle(entries[pos])
            pos += 1
        if view._timer:
            view._cancel_animation()
            view._tick()
        if q.current and (row := view._rows[1]) and row.overflow:
            pixel = view._layer._offsets[-1]
            assert pixel >= previous
            if pixel != previous:
                speeds.append(pixel - previous)
            previous = pixel
            if pixel == round(row.overflow) and reached is None:
                reached = now
        old, started = q.current, q.started
        finished = ready()
        if finished:
            q.advance(now)
        # Observe the last cue through its full reading budget and scroll tail.
        done = (pos == len(entries) and not q.pending and finished and old is q.current
                and old is not None and now - started >= reading_seconds(q.units, 6.))
        if q.current is not old or done:
            if old:
                budget = reading_seconds(reading_units(old.chinese_text), 6.)
                exposure.append(min(1., (now - started) / budget))
            if old and view._rows[1].overflow:
                assert reached is not None
                tails.append(now - reached)
            if done:
                break
            previous, reached = 0, None
            if q.current:
                assert q.current.index == len(delays) + 1
                delays.append(now - q.current.received_at)
        key = state.visible_ids[1], bool(q.pending)
        if last != key:
            options = dict(waiting=key[1]) if hasattr(view, "chinese_finished") else {}
            view.render_lines("", state.chinese_line, cue_ids=(0, key[0]), show_russian=False,
                              russian_font_size=20, chinese_font_size=34, **options)
            if old is not q.current and q.current and view._rows[1].overflow:
                wide += 1
            last = key
        peak = max(peak, len(q.pending))
        now = round(now + .05, 2)
        assert now < entries[-1].received_at + 600
    root.destroy()
    assert len(delays) == len(entries) and len(tails) == wide
    return dict(cues=len(entries), overflow=wide, max_pending=peak,
                waits_s_p50_p95_max=np.percentile(delays, [50, 95, 100]).round(3).tolist(),
                moving_pixels_per_50ms_p50_p95_max=np.percentile(speeds, [50, 95, 100]).tolist() if speeds else [],
                full_reading_budget=exposure.count(1.), mean_budget_fraction=round(float(np.mean(exposure)), 4),
                shortest_tail_ms=round(min(tails)*1000) if tails else None, history=len(state.entries))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("srt", type=Path)
    parser.add_argument("log", type=Path)
    args = parser.parse_args()
    print(json.dumps(run(list(trace(args.srt, args.log)))))
