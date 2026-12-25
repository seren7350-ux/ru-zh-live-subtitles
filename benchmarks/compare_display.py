"""Compare two display-only replays with each other and the original GUI trace."""
from __future__ import annotations

import argparse
from collections import Counter
from itertools import groupby, pairwise
import json
from pathlib import Path
from statistics import mean

from classroom_pacing import continuous, distribution
from live_subtitles.gui.reading import MIN_HOLD, reading_units
from replay_display import LAYOUTS, clause_time, events, fingerprint, load, recorded


def attribute_gap(previous, at, before, cue, ready, same_cue):
    """Partition elapsed time. A late paint may already be past a source gap."""
    candidate = ready
    if not same_cue and cue["stage"]["end_to_clause"] is not None:
        candidate = min(ready, clause_time(cue))
    no_text_until = min(at, max(previous, candidate))
    ready_until = min(at, max(previous, ready))
    silence = 0.
    if not same_cue and not continuous(before, cue):
        silence = max(0., min(cue["start"], no_text_until) - max(before["end"], previous))
    return (silence, no_text_until - previous - silence, ready_until - no_text_until, at - ready_until)


def bursts(gaps, n=2, slow=6., fast=2.):
    """Count once per long gap. Never join observations across a pause."""
    return sum(g is not None and g >= slow - 1e-6 and j + n < len(gaps)
               and all(t is not None and t <= fast + 1e-6 for t in gaps[j + 1:j + n + 1])
               for j, g in enumerate(gaps))


def movement(paint, after, cue):
    if "positions" in paint:
        if not after or len(after) < len(paint["positions"]):
            raise ValueError("A visible row went missing")
        return max(abs(x - y) for a, b in zip(paint["positions"], after) for x, y in zip(a, b))
    if "shift_px" in cue and "vertical_shift_px" in cue:
        return max(cue["shift_px"], cue["vertical_shift_px"])
    return None


def summarize(cues, paints):
    """Score only new characters. A retained prefix incurs no second credit."""
    additions, active, gaps, waits, first, last, dwell = [], [], [], [], [], [], []
    shifts, turns, parts, long, speeds, ready_first, ready_last = [], [], [], [], [], [], []
    previous = None
    index = end = 0
    page_at = page_units = 0.
    for paint in paints:
        number, at, stop = paint["cue"], paint["at"], paint["end"]
        if not 1 <= number <= len(cues) or paint["kind"] not in ("clause", "retained", "opening", "page"):
            raise ValueError("Invalid paint")
        if number != index:
            if number != index + 1 or index and end != len(cues[index - 1]["zh"]):
                raise ValueError("Missing or unordered cue")
            index, end = number, 0
        cue = cues[index - 1]
        start = end
        if not start < stop <= len(cue["zh"]):
            raise ValueError("Duplicated or missing addition")
        additions.append(cue["zh"][start:stop])
        end = stop
        ready = cue["translated_ready"]
        early = paint["kind"] in ("clause", "retained")
        if early:
            if start or cue["stage"]["end_to_clause"] is None or stop == len(cue["zh"]):
                raise ValueError("Unexpected early clause")
            ready = clause_time(cue)
        if paint["kind"] == "opening" and (start or stop == len(cue["zh"])):
            raise ValueError("Invalid paced opening")
        if at < ready - .001:
            raise ValueError("Future text on screen")
        if not start:
            first.append(at - cue["end"])
            ready_first.append(at - ready)
        if end == len(cue["zh"]):
            last.append(at - cue["end"])
            ready_last.append(at - cue["translated_ready"])
        if paint["kind"] != "clause" and (not start or previous["kind"] == "clause"):
            waits.append(paint.get("confirmed", at) - cue["translated_ready"])
        if paint["kind"] == "retained":
            if paint["confirmed"] < at:
                raise ValueError("Invalid confirmation time")
            moved = movement(paint, paint.get("confirmed_positions"), cue)
            if moved is not None:
                shifts.append(moved)
        same_page = previous and previous["kind"] in ("opening", "clause")
        if previous:
            gap = at - previous["at"]
            if gap <= 0:
                raise ValueError("Non-increasing paint clock")
            before = cues[previous["cue"] - 1]
            speaking = bool(start) or continuous(before, cue)
            if not same_page:
                dwell.append(gap)
                speeds.append(max(page_units / (at - page_at), reading_units(additions[-2]) / gap))
                turns.append(at - page_at if speaking else None)
            elif not start or paint["kind"] != "page":
                raise ValueError("An opening did not grow in place")
            else:
                moved = movement(previous, paint.get("positions"), cue)
                if moved is not None:
                    shifts.append(moved)
            partition = attribute_gap(previous["at"], at, before, cue, ready, bool(start))
            parts.append(partition)
            if speaking:
                active.append(abs(reading_units(additions[-1]) - reading_units(additions[-2])))
                gaps.append(gap)
                if gap >= 6. - 1e-6:
                    long.append(partition)
            else:
                gaps.append(None)
        if not same_page:
            page_at, page_units = at, 0.
        page_units += reading_units(additions[-1])
        previous = paint
    if (not index or index != len(cues) or len(last) != index or len(waits) != index
            or dwell and min(dwell) < MIN_HOLD - .001 or min(waits) < -.001
            or max(speeds, default=0.) > 15.001):
        raise ValueError("Incomplete coverage or missing reading time")
    intervals = [g for g in gaps if g is not None]
    counts = Counter(p["cue"] for p in paints)
    units = list(map(reading_units, additions))

    def totals(rows):
        return {key: sum(row[j] for row in rows) for j, key in enumerate(
            ("possible_pause", "upstream", "unshown_clause", "display"))}

    return dict(
        cues=index, updates=len(paints), prefixes=sum(p["kind"] in ("clause", "retained") for p in paints),
        openings=sum(p["kind"] == "opening" for p in paints),
        chars=distribution(map(len, additions)), units=distribution(units),
        adjacent_units=distribution(active), short=sum(u <= 6 for u in units),
        short_split=sum(u <= 6 and counts[p["cue"]] > 1 for p, u in zip(paints, units, strict=True)),
        large=sum(u >= 25 for u in units), continuous_s=distribution(intervals),
        adjacent_s=distribution(abs(b - a) for a, b in pairwise(gaps) if a is not None and b is not None),
        under_half_s=sum(g < .5 - 1e-6 for g in intervals), long=len(long),
        long_fast=bursts(gaps, 1), long_fast_fast=bursts(gaps), broad_bursts=bursts(gaps, 2, 5., 2.5),
        replacement_bursts=bursts(turns), replacement_broad=bursts(turns, 2, 5., 2.5),
        replacement_s=distribution(t for t in turns if t is not None),
        elapsed_s=totals(parts), continuous_long_s=totals(long),
        end_first_s=distribution(first), ready_first_s=distribution(ready_first),
        ready_last_s=distribution(ready_last), reading_speed=distribution(speeds),
        end_last_s=distribution(last), queue_s=distribution(waits),
        quarter_queue_s=[mean(waits[i*index//4:(i+1)*index//4]) for i in range(4)] if index >= 4 else [],
        longest_wait_streak=max((len(list(group)) for high, group in groupby(waits, lambda w: w > .5)
                                 if high), default=0),
        minimum_hold_s=min(dwell, default=None), positions_checked=len(shifts), shift_over_px=sum(s > 1 for s in shifts),
    )


def compare(cues, before, after):
    if (before["tape"] != after["tape"] or before["tape"] != fingerprint(events(cues))
            or before["recorded"] != recorded(cues) or
            any(before[k] != after[k] for k in ("cues", "poll_ms", "recorded", "units", "generated"))):
        raise ValueError("Different input or timing")
    result = dict(recorded=summarize(cues, before["recorded"]))
    for name in LAYOUTS:
        if name not in before and name not in after:
            continue
        if name not in before or name not in after or before[name]["geometry"] != after[name]["geometry"]:
            raise ValueError(f"Geometry differs for {name}")
        result[name] = {
            label: dict(peak=run[name]["peak"], **summarize(cues, run[name]["paints"]))
            for label, run in (("before", before), ("after", after))
        }
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("before", type=Path)
    parser.add_argument("after", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    _, inputs = load(args.directory)
    pair = [json.loads((path / "display.json").read_text("utf8")) for path in (args.before, args.after)]
    scores = compare(inputs, *pair)
    with args.output.open("x", encoding="utf8") as out:
        json.dump(scores, out, indent=2, allow_nan=False)
