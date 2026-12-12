"""Compare two pairs of real-time GUI replays without retaining any speech or captions."""
import argparse
import hashlib
import json
from itertools import pairwise
from pathlib import Path

import numpy as np
import soundfile as sf
from sacrebleu import corpus_chrf

from compare_asr import distance, words


def file_hash(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def quality(path, clips, samples):
    # Assign each cue by its audio midpoint, then undo splits inside each clip.
    ends = np.cumsum([sf.info(clips / s["file"]).duration + 1 for s in samples])
    ru, zh = [""] * len(samples), [""] * len(samples)
    for block in path.read_text("utf-8-sig").strip().split("\n\n"):
        _, interval, source, target = block.splitlines()
        times = []
        for stamp in interval.split(" --> "):
            h, m, s = map(float, stamp.replace(",", ".").split(":"))
            times.append(h * 3600 + m * 60 + s)
        i = np.searchsorted(ends, sum(times) / 2)
        ru[i] += " " + source
        zh[i] += target
    ref = [words(s["ru"]) for s in samples]
    edits = sum(distance(r, words(t)) for r, t in zip(ref, ru, strict=True))
    return dict(ru_edits=edits, ru_words=sum(map(len, ref)),
                zh_chrf=round(corpus_chrf(zh, [[s["zh"] for s in samples]]).score, 4))


def distribution(values):
    return [round(float(t), 1) for t in np.percentile(values, [50, 95, 100])]


def summarize(path, clips, samples):
    data = json.loads((path / "report.json").read_text("utf8"))
    file, = path.glob("*.srt")
    source = path / "russian" / file.name
    rows = data["display_seconds_since_listening"].values()
    lines = data["chinese_paints"]
    audio, mt, gui = data["capture"], data["subtitles"], data["gui"]
    assert not data["errors"] and not data["gui_exit"] and not data["exitcode"]
    assert audio["dequeued_blocks"] == audio["enqueued_blocks"]
    assert not (audio["dropped_blocks"] or audio["sequence_gaps"] or gui["event_queue_overflows"])
    assert audio["worker_exited"] and mt["worker_exited"] and audio["microphone_closed"]
    assert len(rows) == gui["confirmed_sources"] == mt["successful_segments"] == gui["displayed_subtitles"]
    assert not mt["failed_segments"] and not mt["skipped_segments"]
    delays = {k: [round(1000 * (row[k] - row["end"]), 2) for row in rows]
              for k in ("first_matching", "full_matching", "translated_ready", "translation")}
    return dict(
        version=data["version"], device=data["translation_device"], blocks=audio["dequeued_blocks"],
        cues=len(rows), pretranslations=mt.get("pretranslations"), hits=mt.get("pretranslation_hits"),
        provisional=sum(x["provisional"] for x in lines),
        withdrawals=data["withdrawn_preview_count"],
        same_id_changes=sum(a["cue"] == b["cue"] for a, b in pairwise(lines)),
        recentered=sum(a["cue"] == b["cue"] and a["x"] != b["x"] for a, b in pairwise(lines)),
        nonempty_under_500ms=sum(bool(a["chars"]) and b["at"] - a["at"] < .5 for a, b in pairwise(lines)),
        blanks_under_500ms=sum(not a["chars"] and b["at"] - a["at"] < .5 for a, b in pairwise(lines)),
        backwards=sum(a["cue"] > b["cue"] > 0 for a, b in pairwise(lines)),
        cpu_seconds=round(data["replay_tree_cpu_seconds"], 2),
        rss_mib=round(data["peak_tree_rss_mib"]), private_mib=round(data["peak_tree_private_mib"]),
        russian_sha256=file_hash(source), bilingual_sha256=file_hash(file),
        **quality(file, clips, samples),
        ms_p50_p95_max={k: distribution(v) for k, v in delays.items()}, cue_ms=delays,
        # Times since ListeningEvent. A negative ID marks a provisional line, zero an empty line.
        paints_ms_signed_id_chars=[[round(1000*x["at"]), -x["cue"] if x["provisional"] else x["cue"],
                                    x["chars"]] for x in lines],
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    args = parser.parse_args()
    clips = args.root / "fleurs"
    manifest = json.loads((clips / "manifest.json").read_text("utf8"))
    output = dict(fleurs_revision=manifest["revision"])
    samples = manifest["samples"]
    assert len(samples) == 24
    for name, suffix, group in (("six", "", samples[:6]), ("rest", "18", samples[6:])):
        output[name] = dict(wav_sha256=file_hash(args.root / (name + ".wav")),
                            ids=[s["id"] for s in group])
        for version in ("base", "final"):
            output[name][version] = summarize(args.root / (version + suffix), clips, group)
    print(json.dumps(output, indent=2))


if __name__ == "__main__":
    main()
