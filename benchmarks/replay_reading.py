"""Replay a classroom export in memory. Only aggregate measurements leave the ZIP."""

from __future__ import annotations

import argparse
from bisect import bisect_right
from dataclasses import dataclass
from datetime import datetime
import json
import math
from pathlib import Path
import re
from statistics import median, quantiles
from zipfile import ZipFile

from live_subtitles.gui.pagination import paginate
from live_subtitles.gui.reading import MIN_HOLD, ReadingQueue, reading_units
from live_subtitles.gui.state import SubtitleEntry


@dataclass(frozen=True)
class Cue:
    entry: SubtitleEntry
    start: float
    duration: float


def seconds(timecode):
    h, m, s = timecode.replace(",", ".").split(":")
    return int(h) * 3600 + int(m) * 60 + float(s)


def load_class(path):
    with ZipFile(path) as z:
        (name,) = [n for n in z.namelist() if n.endswith(".srt") and "/" not in n]

        def blocks(member):
            return [
                b.splitlines()
                for b in z.read(member)
                .decode("utf-8-sig")
                .replace("\r\n", "\n")
                .strip()
                .split("\n\n")
            ]

        bilingual, russian = blocks(name), blocks("russian/" + name)
        (worker,) = [
            n for n in z.namelist() if re.fullmatch(r"logs/worker-\d+\.log", n)
        ]
        done = {}
        for line in z.read(worker).decode("utf8").splitlines():
            if m := re.search(r"Translation stage finished; segment=(\d+);", line):
                index = int(m[1])
                if index in done:
                    raise ValueError("Duplicated translation completion")
                done[index] = datetime.fromisoformat(line[:23].replace(",", "."))
        prefs = json.loads(z.read("preferences.json"))["preferences"]
    if len(done) != len(bilingual):
        raise ValueError("Incomplete translation timeline")
    result = []
    for i, (row, source) in enumerate(zip(bilingual, russian, strict=True), 1):
        number, times, ru, zh = row
        assert int(number) == i and source == row[:3]
        start, end = map(seconds, times.split(" --> "))
        result.append(
            Cue(
                SubtitleEntry(
                    i, ru, zh, (done[i] - done[1]).total_seconds(), None, None
                ),
                start,
                end - start,
            )
        )
    assert all(
        a.entry.received_at <= b.entry.received_at for a, b in zip(result, result[1:])
    )
    return result, prefs


class Trial(ReadingQueue):
    """Use the real queue and a separate immediate-replacement control."""

    def __init__(self, mode):
        if mode not in ("shipping", "immediate"):
            raise ValueError("Unknown comparison")
        super().__init__()
        self.immediate = mode == "immediate"

    def hold(self, now, *, more_pages=False):
        return 0. if self.immediate else super().hold(now, more_pages=more_pages)


def replay(cues, mode, width_units):
    """Virtual 50 ms clock. Character widths are estimates, not GUI timings."""
    if not cues or width_units <= 0:
        raise ValueError("Expected cues and a positive line width")
    q = Trial(mode)
    arrivals = [c.entry.received_at for c in cues]
    delays, holds = [], []
    shown, pages = set(), ()
    pos = page = peak = long_gaps = 0
    now = 0.
    while pos < len(cues) or q.pending or page + 1 < len(pages):
        if not q.pending and page + 1 >= len(pages):
            now = max(now, (math.ceil(arrivals[pos] * 20) - 1) / 20)
        now = round(now + .05, 2)
        end = bisect_right(arrivals, now, pos)
        for cue in cues[pos:end]:
            q.append(cue.entry)
        pos = end
        peak = max(peak, len(q.pending))
        more = page + 1 < len(pages)
        if not q.due(now, more_pages=more) or (not more and not q.pending):
            continue
        if q.current:
            holds.append(now - q.started)
            long_gaps += int(q.units <= 8 and holds[-1] > 10)
        if more:
            page += 1
        else:
            entry = q.advance(now)
            assert entry is not None and entry.index not in shown
            shown.add(entry.index)
            delays.append(now - entry.received_at)
            page = 0
            pages = paginate(entry.chinese_text, round(width_units * 2), 2,
                             lambda s: round(reading_units(s) * 2))
        q.update_page(pages[page].text, now, painted=True)
    # No successor ends the final page. Its minimum budget is available in full.
    assert len(shown) + q.skipped == len(cues)
    return dict(
        count=len(cues), shown=len(shown), skipped=q.skipped, pages=len(holds) + 1,
        pending_peak=peak, short_over_10s=long_gaps,
        full_budget_pct=round(100 * (1 + sum(h + 1e-9 >= MIN_HOLD for h in holds)) / (1 + len(holds)), 2),
        delay_median=round(median(delays), 3),
        delay_p95=round(quantiles(delays, n=100, method="inclusive")[94], 3) if len(delays) > 1 else delays[0],
        delay_max=round(max(delays), 3),
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--report", type=Path, help="Aggregate estimates only, without classroom text")
    args = parser.parse_args()
    cues, prefs = load_class(args.archive)
    width = (prefs["window_rect"][2] - 12) / (prefs["chinese_font_size"] * 96 / 72)
    results = {kind: replay(cues, kind, width) for kind in ("immediate", "shipping")}
    print(json.dumps(results, indent=2))
    if args.report:
        with args.report.open("x", encoding="utf8") as out:
            json.dump(results, out, indent=2)
            out.write("\n")
