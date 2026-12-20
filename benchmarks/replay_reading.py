"""Replay a classroom export in memory. Only aggregate measurements leave the ZIP."""

from __future__ import annotations

import argparse
from bisect import bisect_right
from collections import deque
from dataclasses import dataclass, replace
from datetime import datetime
import json
import math
from pathlib import Path
import re
from statistics import mean, median, quantiles
from zipfile import ZipFile

from live_subtitles.gui.reading import (
    CATCHUP_RATE,
    NORMAL_RATE,
    WAIT_LIMIT,
    ReadingQueue,
    reading_seconds,
    reading_units,
)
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
    """Counterfactual changes to the shipped queue, for comparing individual decisions."""

    def __init__(self, mode):
        super().__init__(retain_current=True)
        self.mode = mode
        # Only this synthetic control bypasses the shipped minimum hold.
        if mode == "immediate":
            self.options = replace(self.options, min_hold=0.)
        self.rate = 5.5

    def hold(self, now, *, more_pages=False):
        if self.mode in ("immediate", "upstream", "floor"):
            return 0.0 if self.mode == "immediate" else 1.5
        if self.mode == "fast":
            return reading_seconds(self.units, 8)
        if self.mode == "ramp":
            age = now - self.pending[0].received_at
            return reading_seconds(self.units, 5.5 + 2.5 * min(1, age / 4))
        if (
            self.mode in ("speech+queue", "output+queue")
            and now - self.pending[0].received_at >= WAIT_LIMIT
        ):
            return reading_seconds(self.units, CATCHUP_RATE)
        if self.mode in (
            "speech-5m",
            "output-5m",
            "speech+queue",
            "output+queue",
            "length",
        ):
            return reading_seconds(self.units, self.rate)
        return super().hold(now, more_pages=more_pages)


def pct95(values):
    return (
        round(quantiles(values, n=100, method="inclusive")[94], 3)
        if len(values) > 1
        else values[0]
    )


def replay(cues, mode, width_units):
    q = Trial(mode)
    recent = deque()
    times, pages, pending_peak = [], [], 0
    words = units = speech = 0.0
    arrivals = [c.entry.received_at for c in cues]
    shown_at = {}
    last_ids = ()
    groups = []
    now = 0.0
    pos = 0
    while pos < len(cues) or q.pending:
        now = round(now + 0.05, 2)
        end = bisect_right(arrivals, now, pos)
        for cue in cues[pos:end]:
            entry = cue.entry
            if mode == "immediate" or mode == "upstream":
                q.pending.clear()
            q.pending.append(entry)
            if mode in ("speech-5m", "output-5m", "speech+queue", "output+queue"):
                sample = (
                    entry.received_at,
                    len(entry.russian_text.split()),
                    reading_units(entry.chinese_text),
                    cue.duration,
                )
                recent.append(sample)
                words += sample[1]
                units += sample[2]
                speech += sample[3]
                while recent and now - recent[0][0] > 300:
                    _, w, u, s = recent.popleft()
                    words -= w
                    units -= u
                    speech -= s
                if now >= 30:
                    # Speech hypothesis: three Russian words/s of speech maps to 5.5 Chinese units/s.
                    q.rate = max(
                        4,
                        min(
                            8,
                            (
                                words / max(speech, 1) * 5.5 / 3
                                if mode.startswith("speech")
                                else units / min(now, 300) * 1.35
                            ),
                        ),
                    )
        pos = end
        pending_peak = max(pending_peak, len(q.pending))
        promoted = q.advance(now)
        ids = last_ids if q.current else ()
        if promoted:
            page = [promoted]
            if mode == "pair" and q.pending:
                other = q.pending[0]
                units2 = reading_units(other.chinese_text)
                if (
                    max(q.units, units2) <= 8
                    and other.received_at - promoted.received_at <= 2.5
                    and other.index == promoted.index + 1
                    and q.units + units2 + 1.5 <= width_units
                ):
                    page.append(q.pending.popleft())
                    q.units += units2 + 0.5
            ids = tuple(e.index for e in page)
            for entry in page:
                assert entry.index not in shown_at
                shown_at[entry.index] = now
            groups.append(ids)
        if ids != last_ids:
            times.append(now)
            pages.append(ids)
            last_ids = ids
        if not q.pending and pos < len(cues):
            now = max(now, (math.ceil(arrivals[pos] * 20) - 1) / 20)
    # End observation after the historical final-cue window. No GUI expiry
    # event is needed to account for the last page's reading time.
    if q.current:
        times.append(q.started + reading_seconds(q.units, NORMAL_RATE) + 3.0)
    dwell = {}
    for start, stop, page in zip(times, times[1:], pages):
        needs = [
            reading_seconds(reading_units(cues[i - 1].entry.chinese_text), 6)
            for i in page
        ]
        for i, need in zip(page, needs):
            dwell[i] = (stop - start) * need / sum(needs)
    assert list(shown_at) == sorted(shown_at)

    def summarize(subset):
        available, delays, satisfied = [], [], []
        for cue in subset:
            entry = cue.entry
            need = reading_seconds(reading_units(entry.chinese_text), 6)
            available.append(min(1, dwell.get(entry.index, 0) / need))
            satisfied.append(dwell.get(entry.index, 0) + 1e-9 >= need)
            if entry.index in shown_at:
                delays.append(shown_at[entry.index] - entry.received_at)
        return dict(
            count=len(subset),
            shown=len(delays),
            effective_read_pct=round(mean(available) * 100, 2),
            full_budget_pct=round(mean(satisfied) * 100, 2),
            delay_median=round(median(delays), 3),
            delay_p95=pct95(delays),
            delay_max=round(max(delays), 3),
        )

    return dict(
        **summarize(cues),
        pending_peak=pending_peak,
        paired=sum(len(g) > 1 for g in groups),
        long_under_2s=sum(
            len(c.entry.chinese_text) >= 15 and dwell.get(c.entry.index, 0) < 2
            for c in cues
        ),
        short_over_10s=sum(
            reading_units(c.entry.chinese_text) <= 8
            and dwell.get(c.entry.index, 0) > 10
            for c in cues
        ),
        last_third=summarize(cues[len(cues) * 2 // 3 :]),
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument(
        "--report",
        type=Path,
        help="write aggregate results only, without classroom text",
    )
    args = parser.parse_args()
    cues, prefs = load_class(args.archive)
    width = (prefs["window_rect"][2] - 12) / (prefs["chinese_font_size"] * 96 / 72)
    results = {}
    for mode in (
        "immediate",
        "upstream",
        "floor",
        "length",
        "fast",
        "speech-5m",
        "output-5m",
        "speech+queue",
        "output+queue",
        "ramp",
        "pair",
        "shipping",
    ):
        results[mode] = replay(cues, mode, width)
        print(mode, json.dumps(results[mode]))
    if args.report:
        with args.report.open("x", encoding="utf8") as out:
            json.dump(results, out, indent=2)
            out.write("\n")
