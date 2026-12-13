"""Measure both builds against the same word clock, even when cue boundaries change."""
import argparse
from bisect import bisect_left
import hashlib
import json
from pathlib import Path
import statistics

from check_classroom_release import audit, read_srt

# Continuous speech around the long-sentence regression and a separate math lecture.
EXCERPTS = (("zaliznyak", 1380, 128), ("savvateev", 288, 128))
GAP = 4


def prepare(dataset, output):
    import numpy as np
    import soundfile as sf
    from replay_lecture import read_lecture

    parts = []
    for name, start, seconds in EXCERPTS:
        audio, _ = read_lecture(dataset, name)
        if parts:
            parts.append(np.zeros(GAP * 16000, np.float32))
        parts.append(audio[start * 16000:(start + seconds) * 16000])
    if output.exists():
        raise FileExistsError(output)
    sf.write(output, np.concatenate(parts), 16000, subtype="FLOAT")


def word_clock(wav, assets, output):
    """Run the v1.0.0 acoustic decoder once to fix word times for both builds."""
    import soundfile as sf
    from live_subtitles import __version__
    from live_subtitles.asr.native_cpu import NativeCpuRecognizer
    from live_subtitles.realtime.native_segments import NativeSegmenter
    from live_subtitles.realtime.vad_model import SileroOnnxVad
    from replay_lecture import blocks

    if __version__ != "1.0.0":
        raise ValueError("Use v1.0.0 on PYTHONPATH to record the reference clock")
    audio, rate = sf.read(wav, dtype="float32")
    if rate != 16000 or audio.ndim != 1:
        raise ValueError("Expected 16 kHz mono audio")
    recognizer = NativeCpuRecognizer(assets / "asr")
    recognizer.prepare()
    vad = SileroOnnxVad(assets / "vad/silero_vad.onnx")
    vad.prepare()
    clock = []

    class Reference(NativeSegmenter):
        def _decode(self, final=False):
            super()._decode(final)
            if final:
                self.packet = self.words.copy()

        def _commit(self, segment):
            result = super()._commit(segment)
            for cue in result:
                emitted = cue.russian_text.split()
                for word, token in zip(self.packet, emitted):
                    if word.text != token:
                        raise ValueError("Unexpected token boundary")
                    end = min(cue.end_sample / rate, cue.start_sample / rate + word.end)
                    clock.append((token, round(end, 6)))
            return result

    model = Reference(recognizer)
    for offset, block, n in blocks(audio):
        model.process(block, vad.speech_probability(block), offset/rate, valid_samples=n)
    model.flush()
    with output.open("x", encoding="utf8") as stream:
        for item in clock:
            print(json.dumps(item, ensure_ascii=False), file=stream)


def summary(data):
    if len(data) < 2:
        return dict(n=len(data), median=data[0] if data else None, p95=None, maximum=max(data, default=None))
    return dict(n=len(data), median=round(statistics.median(data), 3),
                p95=round(statistics.quantiles(data, n=100, method="inclusive")[94], 3),
                maximum=round(max(data), 3))


def measure(folder, words):
    checks = audit(folder)
    if not checks["passed"]:
        raise ValueError(checks["checks"])
    report = json.loads((folder / "report.json").read_text("utf8"))
    cues = read_srt(next(folder.glob("*.srt")))
    timing = report["display_seconds_since_listening"]
    rows = [timing[str(i+1)] for i in range(len(cues))]
    tokens = [lines[0].split() for _, lines in cues]
    if [word for cue in tokens for word in cue] != [w[0] for w in words]:
        raise ValueError("Russian transcript differs from reference")
    ends = []
    count = 0
    for cue in tokens:
        count += len(cue)
        ends.append(count)
    shown = [row["translation"] for row in rows]
    gaps = [b-a for a, b in zip(shown, shown[1:])]
    changes = report["chinese_paints"]
    holds = [b["at"] - a["at"] for a, b in zip(changes, changes[1:]) if a["cue"]]
    painted = [p["cue"] for p in changes if p["cue"]]
    if any(p["provisional"] for p in changes) or painted != list(range(1, len(cues)+1)):
        raise ValueError("Unexpected draft, duplicate or skipped caption")
    # Exclude joins and long breaks in the reference speech from this subset.
    active = [gap for gap, start, stop in zip(gaps, ends, ends[1:])
              if all(words[i][1] - words[i-1][1] < 3 for i in range(start, stop))]
    groups, paints = {}, {}
    for label, indices in (
        ("words", range(1, count+1)),
        ("sentences", [i for i, w in enumerate(words, 1) if w[0].endswith((".", "!", "?"))]),
    ):
        # First paint of the cue containing the given word, not its exact glyph.
        samples = [(rows[bisect_left(ends, i)], words[i-1][1]) for i in indices]
        groups[label] = {}
        for key in ("confirmed_ready", "translated_ready", "translation"):
            values = [row[key] - end for row, end in samples]
            groups[label][key] = summary(values)
            if key == "translation":
                paints[label] = values
        groups[label]["over_9s"] = sum(d >= 9 for d in paints[label])
        start = 0
        for lecture, _, duration in EXCERPTS:
            groups[label][lecture] = summary([row["translation"] - end for row, end in samples
                                              if start < end <= start + duration])
            start += duration + GAP
    metrics = dict(cues=len(cues), display_gap=summary(gaps), gaps_over_9s=sum(g >= 9 for g in gaps),
                continuous_gap=summary(active), continuous_gaps_over_9s=sum(g >= 9 for g in active),
                shortest_hold=round(min(holds), 3), delays=groups,
                first_paint=round(shown[0], 3), longest_chinese=max(len(lines[1]) for _, lines in cues),
                overflow_cues=sum(p["overflow"] > 0 for p in changes),
                queue_wait=summary([r["translation"]-r["translated_ready"] for r in rows]),
                processed=report["capture"]["processed_blocks"], backend=report["translation_device"],
                cpu_seconds=round(report["replay_tree_cpu_seconds"], 2),
                checks=checks["checks"])
    return metrics, paints


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    build = sub.add_parser("prepare")
    build.add_argument("dataset", type=Path)
    build.add_argument("wav", type=Path)
    clock = sub.add_parser("clock")
    for name in ("wav", "assets", "output"):
        clock.add_argument(name, type=Path)
    compare = sub.add_parser("compare")
    for name in ("wav", "clock", "before", "after", "output"):
        compare.add_argument(name, type=Path)
    args = parser.parse_args()
    if args.command == "clock":
        word_clock(args.wav, args.assets, args.output)
        return
    if args.command == "prepare":
        prepare(args.dataset, args.wav)
        return
    words = [json.loads(line) for line in args.clock.read_text("utf8").splitlines()]
    before, old = measure(args.before, words)
    after, new = measure(args.after, words)
    paired = {}
    for label in old:
        gains = [a-b for a, b in zip(old[label], new[label], strict=True)]
        paired[label] = dict(earlier_over_1s=sum(g > 1 for g in gains),
                             later_over_1s=sum(g < -1 for g in gains),
                             best_gain=round(max(gains), 3), worst_gain=round(min(gains), 3))
    result = dict(excerpts=EXCERPTS, gap_seconds=GAP, wav_sha256=hashlib.sha256(args.wav.read_bytes()).hexdigest(),
                  before=before, after=after, paired=paired)
    with args.output.open("x", encoding="utf8") as out:
        json.dump(result, out, indent=2)
        out.write("\n")


if __name__ == "__main__":
    main()
