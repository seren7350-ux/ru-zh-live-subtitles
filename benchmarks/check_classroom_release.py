"""Audit both SRT files, callback counts and display timing from a wall-clock GUI replay."""
import argparse
import json
import re
from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from statistics import median, quantiles


def read_srt(path):
    cues = []
    for index, block in enumerate(path.read_text(encoding="utf8").strip().split("\n\n"), 1):
        number, timestamp, *lines = block.splitlines()
        if int(number) != index:
            raise ValueError(f"Unexpected cue number at {index}")
        cues.append((timestamp, tuple(lines)))
    return cues


def milliseconds(stamp):
    match = re.fullmatch(r"([0-9]{2,}):([0-5][0-9]):([0-5][0-9]),([0-9]{3})", stamp)
    if not match:
        raise ValueError("Invalid SRT timestamp")
    hours, minutes, seconds, millis = map(int, match.groups())
    return ((hours * 60 + minutes) * 60 + seconds) * 1000 + millis


def archive_matches(directory, expected):
    """Independently compare each on-disk cue with the original worker event."""
    files = list(directory.glob("*.srt"))
    if len(files) != 1:
        return False, 0
    try:
        cues = read_srt(files[0])
        if len(expected) != len(cues):
            return False, len(cues)
        previous = 0
        for (stamp, lines), (index, start, end, *texts) in zip(cues, expected, strict=True):
            offsets = tuple(milliseconds(t) for t in stamp.split(" --> "))
            original = tuple(int((Decimal(str(t)) * 1000).quantize(1, ROUND_HALF_UP)) for t in (start, end))
            if index <= previous or offsets != original or lines != tuple(" ".join(text.split()) for text in texts):
                return False, len(cues)
            # SRT numbers are contiguous even if a failed MT task has no event.
            previous = index
    except (OSError, ValueError):
        return False, 0
    return True, len(cues)


def valid_timeline(cues, duration_ms):
    previous = 0
    try:
        for stamp, _ in cues:
            start, end = map(milliseconds, stamp.split(" --> "))
            if not previous <= start < end <= duration_ms:
                return False
            previous = start  # Overlapping cues are allowed.
    except ValueError:
        return False
    return True


def distribution(values):
    if not values:
        return None
    return dict(n=len(values), median=median(values),
                p95=quantiles(values, n=100, method="inclusive")[94] if len(values) > 1 else values[0])


def process_resources(directory, gui_samples, seconds):
    path = directory / "process-memory.jsonl"
    if not path.exists():
        return None
    samples = [json.loads(line) for line in path.read_text(encoding="utf-8-sig").splitlines()]
    if not samples:
        return None
    def instant(row):
        return datetime.fromisoformat(row["utc"]).timestamp()
    # Include only warm, active samples from the same process set.
    start = instant(samples[0])
    active = [r for r in samples if 60 <= instant(r) - start <= seconds - 60]
    if len(active) < 2:
        return None
    duration = instant(active[-1]) - instant(active[0])
    def bounds(values):
        return dict(min=min(values), max=max(values), first=values[0], last=values[-1])
    resources = {}
    for role in ("gui", "worker", "mt"):
        usage = {}
        for field in ("private_mib", "rss_mib", "handles"):
            key = f"{role}_{field}"
            values = [row[key] for row in active if key in row]
            if values:
                usage[field] = bounds(values)
        key = f"{role}_cpu_seconds"
        if key in active[0] and key in active[-1] and duration > 0:
            usage["average_cpu_cores"] = (active[-1][key] - active[0][key]) / duration
        resources[role] = usage
    for key in ("gdi", "user"):
        values = [row[key] for row in gui_samples if 60 <= row["seconds"] <= seconds - 60]
        if values:
            resources["gui"][key] = bounds(values)
    return dict(samples=len(active), window_seconds=duration, processes=resources)


def loss_counts(capture, mt, gui, source_count, bilingual_count, display):
    """Keep each observation separate. Empty decode windows are not a WER estimate."""
    received = gui.get("received_translations", mt["successful_segments"])
    return dict(
        audio_dropped=capture["dropped_blocks"], audio_sequence_gaps=capture["sequence_gaps"],
        asr_empty_windows=capture.get("empty_transcripts"),
        source_events_missing=capture["detected_segments"] - gui["confirmed_sources"],
        translation_not_queued=capture["detected_segments"] - mt.get("enqueued_segments", capture["detected_segments"]),
        translation_skipped=mt["skipped_segments"], translation_failed=mt["failed_segments"],
        translation_abandoned=mt.get("abandoned_segments"),
        translation_events_missing=mt["successful_segments"] - received,
        translated_not_shown=received - gui["displayed_subtitles"],
        partial_cues=len(display["partial_pages"]) if display else None,
        display_interrupted=gui.get("auto_interrupted_displays", 0) + gui.get("manual_interrupted_displays", 0),
        missing_source_srt=gui["confirmed_sources"] - source_count,
        missing_bilingual_srt=received - bilingual_count,
    )


def page_started(report):
    """Confirmation without a new glyph is not a second insertion."""
    clauses = {p["cue"]: p for p in report["chinese_paints"] if p.get("clause") and p.get("matches_final")}
    for page in report["page_paints"]:
        prefix = clauses.get(page.get("cue"))
        if (prefix and not prefix.get("paced") and page.get("page") == 1
                and prefix["chars"] == page["chars"]):
            yield prefix["at"]
        else:
            yield page["at"]


def stable_paints(report):
    """Every optional clause must grow once, in place, into its exact verified final.

    Keep the original provisional flags. A missing, shorter, changed, late
    or repeated prefix fails even if the final SRT happens to be correct.
    """
    paints = report["chinese_paints"]
    if not any(p.get("clause") for p in paints):
        return not (any(p["provisional"] for p in paints) or
                    any("clause" in t for t in report.get("display_seconds_since_listening", {}).values()))
    times = report["display_seconds_since_listening"]
    previous = {b["cue"]: at for a, b, at in zip(report["page_paints"], report["page_paints"][1:],
                                                  page_started(report))
                if a["cue"] != b["cue"]}
    seen = set()
    for i, row in enumerate(paints):
        if not row.get("clause"):
            if row["provisional"]:
                return False
            continue
        cue = row["cue"]
        if (not row["provisional"] or not row.get("matches_final") or row["overflow"]
                or i + 1 == len(paints) or cue in seen):
            return False
        after = paints[i + 1]
        clock = times[str(cue)]
        if (after["cue"] != cue or after["provisional"] or not 0 < row["chars"] < after["chars"]
                or not clock["confirmed_ready"] <= row["at"] < after["at"]
                or row.get("paced") and row["at"] < clock["translated_ready"]
                or row["at"] != clock.get("clause") or after["at"] != clock["translation"]
                or cue in previous and row["at"] - previous[cue] < report["min_hold"] - .001):
            return False
        seen.add(cue)
    return seen == {int(k) for k, v in times.items() if "clause" in v}


def audit(directory, baseline=None):
    report = json.loads((directory / "report.json").read_text("utf8"))
    bilingual_path, = directory.glob("*.srt")
    source_path, = (directory / "russian").glob("*.srt")
    bilingual, source = read_srt(bilingual_path), read_srt(source_path)
    capture, mt, gui = (report[key] for key in ("capture", "subtitles", "gui"))
    count = len(source)
    duration_ms = capture["processed_blocks"] * 512 * 1000 // 16000
    checks = dict(
        clean_exit=(report["exitcode"] == report["gui_exit"] == 0 and not report["errors"]),
        all_blocks=(capture["processed_blocks"] == capture["captured_blocks"]
                    == (report["seconds"] * 16000 + 511) // 512),
        continuous=capture["dropped_blocks"] == capture["sequence_gaps"] == 0,
        all_sources=(count == capture["detected_segments"] == gui["confirmed_sources"] > 0),
        all_translations=(count == len(bilingual) == mt["successful_segments"] == gui["displayed_subtitles"]),
        same_filename=source_path.name == bilingual_path.name,
        valid_timeline=valid_timeline(bilingual, duration_ms),
        complete_cues=(all(len(lines) == 2 and all(line.strip() for line in lines) for _, lines in bilingual)
                       and [(timestamp, lines[:1]) for timestamp, lines in bilingual] == source),
        no_backlog=mt["skipped_segments"] == mt["failed_segments"] == mt["queue_final_depth"] == 0,
        delivered=(gui["preview_updates"] > 0 and gui["events_enqueued"] == gui["events_dequeued"]
                   and gui["event_queue_overflows"] == gui["event_queue_final_depth"] == 0),
        drained=(capture["worker_exited"] and mt["worker_exited"] and capture["microphone_closed"]),
    )
    display = report.get("display_audit")
    if display is not None:
        checks.update(
            archived=(mt["successful_segments"] == len(bilingual)
                      and display.get("archive_complete", display.get("history_complete")) is True
                      and display.get("archived_count") == len(bilingual)),
            no_display_skips=(not display["skipped"] and not display["skipped_fraction"]
                              and not gui["auto_skipped_displays"] and not gui["manual_skipped_displays"]),
            complete_display=(not display["partial_pages"] and not gui["auto_interrupted_displays"]
                              and not gui["manual_interrupted_displays"]),
            aligned=not display["alignment_mismatches"] and not gui["alignment_mismatches"],
            stable_chinese=stable_paints(report),
        )
        options = report["caption_options"]
        if "archive_complete" in display:
            checks.update(
                no_unfinished_translations=(mt.get("abandoned_segments", 0) == 0
                                            and mt["enqueued_segments"] == mt["dequeued_segments"] == count),
                source_events=display["source_matches"] and display["archived_sources"] == gui["archived_sources"] == count,
                bilingual_events=display["bilingual_matches"] and gui["archived_bilingual"] == count,
                all_received=gui["received_translations"] == count and not gui["pending_displays"],
            )
        if "archive_complete" in display or options.get("strict") or options.get("mode") == "study":
            checks["alignment_checked"] = display.get("alignment_checked") == count
        if options.get("long_text", "pages") == "pages":
            pages = report["page_paints"]
            starts = list(page_started(report))
            rows = 2 if options["layout"] == "double" else 1
            hold = options.get("min_hold", report.get("min_hold", 1.5))
            if "archive_complete" in display:
                checks["last_hold"] = (bool(pages) and report.get("closed_at") is not None and hold >= 1.5
                                       and report["closed_at"] - starts[-1] >= hold - .001)
            checks["static_pages"] = (
                len(pages) == gui["displayed_subtitles"] + gui["page_turns"] > 0
                and all(1 <= p["rows"] <= rows and not p["moving"] for p in pages)
                and all(b - a >= hold - .001 for a, b in zip(starts, starts[1:]))
            )
    comparison = None
    if baseline is not None:
        previous = read_srt(baseline)
        # Exclude only an utterance cut short at the end of a shorter run.
        # Equal-length replays must also agree on the final cue.
        common = previous
        if (0 < len(previous) < len(bilingual) and checks["valid_timeline"]
                and valid_timeline(previous, duration_ms)):
            old = previous[-1][0].partition(" --> ")
            new = bilingual[len(previous)-1][0].partition(" --> ")
            if old[0] == new[0] and milliseconds(old[2]) < milliseconds(new[2]):
                common = previous[:-1]
        matches = sum(a == b for a, b in zip(common, bilingual))
        checks["baseline_prefix"] = matches == len(common) > 0
        comparison = dict(baseline_cues=len(previous), comparable=len(common), identical=matches)
    timing = report.get("display_seconds_since_listening", {}).values()
    def delays(first, second):
        return distribution([row[second] - row[first] for row in timing if first in row and second in row])
    return dict(passed=all(checks.values()), checks=checks, sources=count, bilingual=len(bilingual),
                loss_counts=loss_counts(capture, mt, gui, count, len(bilingual), display),
                audio_seconds=capture["audio_seconds"], gui=gui, baseline=comparison,
                resources=process_resources(directory, report["resources"], report["seconds"]),
                same_filename=checks["same_filename"],
                first_preview_after_speech_start=delays("start", "preview"),
                source_display_after_speech_end=delays("end", "source"),
                translation_display_after_speech_end=delays("end", "translation"),
                preview_lead_over_translation=delays("preview", "translation"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("report", type=Path)
    parser.add_argument("--baseline", type=Path)
    args = parser.parse_args()
    result = audit(args.directory, args.baseline)
    with args.report.open("x", encoding="utf8") as output:
        json.dump(result, output, indent=2)
    raise SystemExit(int(not result["passed"]))
