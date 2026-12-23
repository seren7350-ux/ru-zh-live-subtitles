"""Compare audited, real-time GUI replays locally without exporting any text."""
from __future__ import annotations

import argparse
from collections import defaultdict
from itertools import pairwise
import json
from math import isfinite
from pathlib import Path
import re
from statistics import mean, median, pstdev, quantiles

from check_classroom_release import audit, milliseconds, read_srt
from stream_stages import aligned_delivery, load_stages, summarize_delivery
from live_subtitles.gui.reading import reading_units


def distribution(items):
    values = list(items)
    if not values:
        return None
    p95 = quantiles(values, n=100, method="inclusive")[94] if len(values) > 1 else values[0]
    return dict(n=len(values), mean=mean(values), median=median(values), p95=p95,
                max=max(values), sd=pstdev(values))


def conditions(report):
    """The same requested GPU mode is insufficient if one run fell back to CPU."""
    if not re.fullmatch("[0-9a-f]{64}", report["wav_sha256"]) or not report["first_page_layout"]:
        raise ValueError("Missing recording fingerprint or actual caption layout")
    if "page_layouts" in report:
        layouts = report["page_layouts"]
        if len(layouts) != 1 or layouts[0]["layout"] != report["first_page_layout"]:
            raise ValueError("Caption layout changed during playback")
    active = {(r["device"], r["gpu_layers"]) for r in report["translation_backends"] if r["device"]}
    if len(active) != 1 or next(iter(active))[0] != report["translation_device"]:
        raise ValueError("Cannot establish one stable translation device")
    return {key: report[key] for key in (
        "wav_sha256", "seconds", "viewport", "first_page_layout", "caption_options",
        "show_russian", "min_hold", "translation_device", "stall_after", "kill_after",
    )} | dict(gpu_layers=next(iter(active))[1])


def timeline(report, archive):
    """Reconstruct page slices only after the replay verified their exact concatenation."""
    groups = defaultdict(list)
    last = 0
    for row in report["page_paints"]:
        if row["cue"] < last:
            raise ValueError("Out-of-order pages")
        last = row["cue"]
        groups[last].append(row)
    if list(groups) != list(range(1, len(archive) + 1)):
        raise ValueError("Unexpected sequence of displayed cues")
    result = []
    for index, (stamp, (ru, zh)) in enumerate(archive, 1):
        times = report["display_seconds_since_listening"][str(index)]
        start, end = times["start"], times["end"]
        if not all(isfinite(times[key]) for key in
                   ("start", "end", "confirmed_ready", "translated_ready", "translation")):
            raise ValueError("Invalid timestamps")
        if any(abs(ms - actual * 1000) > .501 for ms, actual in
               zip(map(milliseconds, stamp.split(" --> ")), (start, end), strict=True)):
            raise ValueError("Speech times disagree with the archive")
        pages = groups[index]
        if times["translation"] != pages[0]["at"]:
            raise ValueError("Inconsistent first paint time")
        offset = 0
        for number, row in enumerate(pages, 1):
            size = row["chars"]
            if row["page"] != number or row["count"] != len(pages) or size <= 0 or not isfinite(row["at"]):
                raise ValueError("Invalid page boundaries")
            row["units"] = reading_units(zh[offset:offset + size])
            offset += size
        if offset != len(zh):
            raise ValueError("Displayed length differs from translation")
        result.append(dict(**times, pages=pages, ru=ru, zh=zh, stamp=stamp))
    return result


def continuous(a, b):
    # Same utterance or at most one second between the two speech spans.
    return b["start"] - a["end"] <= 1.


def summarize(cues):
    pages = [p for c in cues for p in c["pages"]]
    all_pairs = list(pairwise(pages))
    speech_pairs = [(a, b) for a, b in pairwise(cues) if continuous(a, b)]
    starts = {b["pages"][0]["cue"] for _, b in speech_pairs}
    active = [(a, b) for a, b in all_pairs if a["cue"] == b["cue"] or b["cue"] in starts]
    # Exclude the right-censored final page from speed, not from density or latency.
    return dict(
        cues=len(cues), pages=len(pages), characters=sum(p["chars"] for p in pages),
        all_page_gap_s=distribution(b["at"] - a["at"] for a, b in all_pairs),
        continuous_page_gap_s=distribution(b["at"] - a["at"] for a, b in active),
        continuous_cue_gap_s=distribution(b["translation"] - a["translation"] for a, b in speech_pairs),
        continuous_ready_gap_s=distribution(b["translated_ready"] - a["translated_ready"] for a, b in speech_pairs),
        continuous_over_8s=sum(b["at"] - a["at"] > 8 for a, b in active),
        continuous_over_10s=sum(b["at"] - a["at"] > 10 for a, b in active),
        characters_per_page=distribution(p["chars"] for p in pages),
        adjacent_change=distribution(abs(b["chars"] - a["chars"]) for a, b in active),
        small_pages=sum(p["chars"] <= 6 for p in pages),
        small_final_pages=sum(p["page"] == p["count"] > 1 and p["chars"] <= 6 for p in pages),
        characters_per_s=distribution(a["chars"] / (b["at"] - a["at"]) for a, b in all_pairs),
        reading_units_per_s=distribution(a["units"] / (b["at"] - a["at"]) for a, b in all_pairs),
        ready_to_first_s=distribution(c["translation"] - c["translated_ready"] for c in cues),
        end_to_confirmation_s=distribution(c["confirmed_ready"] - c["end"] for c in cues),
        end_to_ready_s=distribution(c["translated_ready"] - c["end"] for c in cues),
        end_to_first_s=distribution(c["translation"] - c["end"] for c in cues),
        end_to_last_s=distribution(c["pages"][-1]["at"] - c["end"] for c in cues),
        onset_to_first_s=distribution(c["translation"] - c["start"] for c in cues),
    )


def content(before, after):
    """Agreement is reproducibility, never accuracy against a human reference."""
    old = {c["stamp"]: c for c in before}
    matched = [(old[c["stamp"]], c) for c in after if c["stamp"] in old]
    return dict(
        same_speech_spans=len(matched),
        same_russian=sum(a["ru"] == b["ru"] for a, b in matched),
        same_bilingual=sum((a["ru"], a["zh"]) == (b["ru"], b["zh"]) for a, b in matched),
        same_word_stream=" ".join(c["ru"] for c in before) == " ".join(c["ru"] for c in after),
    )


def compare(before, after, splits):
    reports, timelines, runs = [], [], []
    for folder in (before, after):
        check = audit(folder)
        if not check["passed"]:
            raise ValueError(f"Failed replay audit: {[k for k, ok in check['checks'].items() if not ok]}")
        r = json.loads((folder / "report.json").read_text("utf8"))
        if not r["display_audit"].get("archive_complete"):
            raise ValueError("Missing archive verification")
        reports.append(conditions(r))
        timelines.append(timeline(r, read_srt(next(folder.glob("*.srt")))))
        if (folder / "stages.jsonl").exists():
            load_stages(folder, timelines[-1], r)
        runs.append(dict(version=r["version"], layout_tracked="page_layouts" in r,
                         loss_counts=check["loss_counts"],
                         complete=check["sources"], resources=check["resources"],
                         pending_peak=r["gui"]["display_queue_high_watermark"],
                         translation_loads=r["translation_model_loads"]))
    if reports[0] != reports[1]:
        raise ValueError(f"Different replay conditions: {[k for k in reports[0] if reports[0][k] != reports[1][k]]}")
    seconds = reports[0]["seconds"]
    spans = [(0, seconds)]
    if splits:
        spans.extend(pairwise([0, *splits, seconds]))
    windows = []
    for start, stop in spans:
        if not start < stop:
            raise ValueError("Expected strictly increasing split points inside the recording")
        old, new = ([c for c in items if start <= c["start"] < stop] for items in timelines)
        windows.append(dict(start=start, stop=stop, agreement=content(old, new),
                            before=summarize(old), after=summarize(new)))
        windows[-1]["aligned_delivery"] = aligned_delivery(old, new, distribution)
        for label, cues in (("before", old), ("after", new)):
            if cues and "stage" in cues[0]:
                windows[-1][label]["delivery"] = summarize_delivery(cues, distribution)
    return dict(conditions=reports[0], runs=runs, windows=windows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("before", type=Path)
    parser.add_argument("after", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--split", type=float, nargs="+", default=[])
    args = parser.parse_args()
    stats = compare(args.before, args.after, args.split)
    with args.output.open("x", encoding="utf8") as stream:
        json.dump(stats, stream, indent=2, allow_nan=False)
