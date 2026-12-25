"""Additional delivery metrics for --stages replays. Never serialize subtitle text."""
from __future__ import annotations

from itertools import pairwise
import json
from math import isfinite
from pathlib import Path

from live_subtitles.gui.reading import reading_units


def load_stages(directory: Path, cues, report):
    """Bind the result stream to the verified SRT and to actual paint times."""
    rows = [json.loads(line) for line in (directory / "stages.jsonl").read_text("utf8").splitlines()]
    if len(rows) != len(cues) or sum(row["predicted"] for row in rows) != report["subtitles"]["pretranslation_hits"]:
        raise ValueError("Stage trace count disagrees with the replay")
    prefixes = {p["cue"]: p for p in report["chinese_paints"] if p.get("clause")}
    finals = {p["cue"]: p for p in report["chinese_paints"] if not p.get("provisional")}
    for i, (cue, stage) in enumerate(zip(cues, rows, strict=True), 1):
        if (stage["index"] != i or not stage["succeeded"]
                or any(stage[key] != cue[key] for key in ("start", "end"))
                or any(not isfinite(stage[key]) or stage[key] < 0 for key in
                       ("asr", "confirm", "queue", "inference", "processing", "end_to_ready"))):
            raise ValueError("Invalid stage measurement")
        if stage["confirm"] + stage["queue"] + stage["processing"] > stage["end_to_ready"] + .001:
            raise ValueError("Impossible stage durations")
        clause = stage.get("end_to_clause")
        if clause is not None and (stage["clause_matches"] is not True
                                   or not stage["confirm"] <= clause <= stage["end_to_ready"]):
            raise ValueError("Clause revised or outside the translation interval")
        if (i in prefixes) != ("clause" in cue):
            raise ValueError("Incomplete prefix telemetry")
        if i in prefixes:
            count = prefixes[i]["chars"]
            paced = prefixes[i].get("paced", False)
            earliest = cue["translated_ready"] if paced else cue["confirmed_ready"]
            if ((clause is None and not paced) or not prefixes[i]["matches_final"]
                    or not 0 < count <= cue["pages"][0]["chars"] or count >= len(cue["zh"])
                    or paced and count == cue["pages"][0]["chars"]
                    or not earliest <= cue["clause"] < cue["translation"]):
                raise ValueError("Visible prefix missing from the first final page")
            cue["paced"] = paced
            cue["prefix_chars"] = count
            if prefixes[i].get("x") is not None and finals[i].get("x") is not None:
                cue["shift_px"] = abs(finals[i]["x"] - prefixes[i]["x"])
            if prefixes[i].get("y") is not None and finals[i].get("y") is not None:
                cue["vertical_shift_px"] = abs(finals[i]["y"] - prefixes[i]["y"])
        cue["stage"] = stage


def summarize_delivery(cues, distribution):
    """Keep complete pages unchanged. Count a prefix's characters only once."""
    stages = [c["stage"] for c in cues]
    first, additions, dwell = [], [], []
    for cue in cues:
        number = cue["pages"][0]["cue"]
        at = cue.get("clause", cue["translation"])
        first.append(at)
        if "clause" in cue:
            additions.append((number, at, cue["zh"][:cue["prefix_chars"]]))
        offset = 0
        for page in cue["pages"]:
            end = offset + page["chars"]
            start = max(offset, cue.get("prefix_chars", 0))
            if start < end:
                additions.append((number, page["at"], cue["zh"][start:end]))
            if dwell:
                # The next prefix can replace only a fully read preceding page.
                dwell[-1]["until"] = at if not offset else page["at"]
            dwell.append(dict(at=at if start == end else page["at"], units=page["units"]))
            offset = end
    if sum(len(s) for _, _, s in additions) != sum(len(c["zh"]) for c in cues):
        raise ValueError("New content accounting disagrees with the archive")
    active = {b["pages"][0]["cue"] for a, b in pairwise(cues) if b["start"] - a["end"] <= 1.}
    pairs = [(a, b) for a, b in pairwise(additions) if a[0] == b[0] or b[0] in active]
    gaps = [b[1] - a[1] for a, b in pairs]
    if any(b[1] <= a[1] for a, b in pairwise(additions)):
        raise ValueError("Non-monotone delivery times")
    first_output = [s["end_to_ready"] if s.get("end_to_clause") is None else s["end_to_clause"]
                    for s in stages]
    return dict(
        stages=len(stages), predictions_used=sum(s["predicted"] for s in stages),
        generated_clauses=sum(s.get("end_to_clause") is not None for s in stages),
        visible_clauses=sum("clause" in c and not c.get("paced") for c in cues),
        paced_openings=sum(bool(c.get("paced")) for c in cues),
        prefix_origin_shift_px=distribution(c["shift_px"] for c in cues if "shift_px" in c),
        prefix_origin_changed=sum(c.get("shift_px", 0.) > 1. for c in cues),
        prefix_vertical_shift_px=distribution(c["vertical_shift_px"] for c in cues if "vertical_shift_px" in c),
        prefix_vertical_changed=sum(c.get("vertical_shift_px", 0.) > 1. for c in cues),
        visible_lead_s=distribution(c["translation"] - c["clause"] for c in cues if "clause" in c),
        active_asr_s=distribution(s["asr"] for s in stages),
        queue_s=distribution(s["queue"] for s in stages),
        inference_s=distribution(s["inference"] for s in stages),
        confirmed_processing_s=distribution(s["processing"] for s in stages),
        end_to_first_output_s=distribution(first_output),
        end_to_final_output_s=distribution(s["end_to_ready"] for s in stages),
        confirmation_to_first_output_s=distribution(t - s["confirm"] for t, s in zip(first_output, stages, strict=True)),
        confirmation_to_final_output_s=distribution(s["end_to_ready"] - s["confirm"] for s in stages),
        end_to_first_visible_s=distribution(t - c["end"] for c, t in zip(cues, first, strict=True)),
        onset_to_first_visible_s=distribution(t - c["start"] for c, t in zip(cues, first, strict=True)),
        continuous_addition_gap_s=distribution(gaps),
        continuous_addition_over_10s=sum(g > 10. for g in gaps),
        adjacent_addition_change=distribution(abs(len(a[2]) - len(b[2])) for a, b in pairs),
        additional_chars=distribution(len(text) for _, _, text in additions),
        additional_letters_digits=distribution(sum(ch.isalnum() for ch in text) for _, _, text in additions),
        additional_reading_units=distribution(reading_units(text) for _, _, text in additions),
        minimum_final_page_hold_s=min((d["until"] - d["at"] for d in dwell[:-1]), default=None),
        actual_final_page_units_per_s=distribution(d["units"] / (d["until"] - d["at"]) for d in dwell[:-1]),
    )


def aligned_delivery(before, after, distribution):
    """Score completion of exactly the same source words, regardless of new cuts.

    For each original source span, locate the final page covering its last
    word. No credit for exposing a prefix whose target alignment is unknown.
    """
    def words(cues):
        return [w for cue in cues for w in cue["ru"].split()]

    if words(before) != words(after):
        return None
    updated = iter(after)
    covered = goal = 0
    delays, savings = [], []
    for cue in before:
        goal += len(cue["ru"].split())
        while covered < goal:
            new = next(updated)
            covered += len(new["ru"].split())
            delivered = new["pages"][-1]["at"]
        delays.append(delivered - cue["end"])
        savings.append(cue["pages"][-1]["at"] - delivered)
    return dict(original_spans=len(before), matched_words=goal,
                after_end_to_last_on_original_spans_s=distribution(delays),
                paired_savings_s=distribution(savings))
