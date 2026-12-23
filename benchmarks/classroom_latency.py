"""Measure both builds against the same word clock, even when cue boundaries change."""
import argparse
from bisect import bisect_left
import hashlib
import json
from pathlib import Path
import statistics

from check_classroom_release import audit, read_srt, stable_paints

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


def word_clock(wav, assets, output, *, reference_version="1.0.0"):
    """Use a pinned acoustic reference, independent of display and semantic cuts."""
    import soundfile as sf
    from live_subtitles import __version__
    from live_subtitles.asr.native_cpu import NativeCpuRecognizer
    from live_subtitles.realtime.native_segments import NativeSegmenter
    from live_subtitles.realtime.vad_model import SileroOnnxVad
    from replay_lecture import blocks

    if reference_version not in ("1.0.0", "1.1.1") or __version__ != reference_version:
        raise ValueError(f"Use v{reference_version} on PYTHONPATH to record this reference clock")
    audio, rate = sf.read(wav, dtype="float32")
    if rate != 16000 or audio.ndim != 1:
        raise ValueError("Expected 16 kHz mono audio")
    recognizer = NativeCpuRecognizer(assets / "asr")
    recognizer.prepare()
    vad = SileroOnnxVad(assets / "vad/silero_vad.onnx")
    vad.prepare()
    clock = []

    class Reference(NativeSegmenter):
        def _sentence(self):
            # 1.1.1 can publish multiple cues per acoustic stream. Collect
            # its words only at the VAD boundary, on one common timeline.
            return ()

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


def caption_targets(paints, waits):
    """Compare unrounded seconds on the fixed classroom sample, after the archive audit."""
    sentences, words = paints["sentences"], paints["words"]
    if len(sentences) < 2 or len(words) < 2 or len(waits) < 2:
        return {"enough_samples": False}

    def p95(values):
        return statistics.quantiles(values, n=100, method="inclusive")[94]

    return dict(reference_sample=len(sentences) == 35 and len(words) == 456,
                sentence_median=statistics.median(sentences) <= 1., sentence_p95=p95(sentences) <= 3.5,
                word_median=statistics.median(words) <= 3.5, word_p95=p95(words) <= 7.,
                ready_to_paint_p95=p95(waits) <= 1.5)


def page_pattern(pages):
    """Fingerprint pagination independently of timestamps, without storing subtitle text."""
    keys = ("cue", "page", "count", "rows", "chars")
    if not pages or any(not all(k in page for k in keys) for page in pages):
        return None  # Older reports may not contain the individual page sizes.
    pattern = [[p[key] for key in keys] for p in pages]
    return hashlib.sha256(json.dumps(pattern).encode()).hexdigest()


def measure(folder, words, *, fixed_sample=True, wav_sha256=None):
    checks = audit(folder)
    if not checks["passed"]:
        raise ValueError(checks["checks"])
    report = json.loads((folder / "report.json").read_text("utf8"))
    recorded = report.get("wav_sha256")
    if recorded and wav_sha256 and recorded != wav_sha256:
        raise ValueError("The supplied WAV differs from the GUI replay recording")
    cues = read_srt(next(folder.glob("*.srt")))
    if (not words or not all(0 <= end <= report["seconds"] for _, end in words)
            or any(a[1] > b[1] for a, b in zip(words, words[1:]))):
        raise ValueError("Invalid or out-of-range word clock")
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
    # A verified prefix stays on screen through the subsequent full paint.
    # Give it no credit for delivery of any particular reference word.
    painted = [p["cue"] for p in changes if p["cue"] and not p.get("clause")]
    if not stable_paints(report) or painted != list(range(1, len(cues)+1)):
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
        for lecture, _, duration in (EXCERPTS if fixed_sample else ()):
            groups[label][lecture] = summary([row["translation"] - end for row, end in samples
                                              if start < end <= start + duration])
            start += duration + GAP
    waits = [r["translation"] - r["translated_ready"] for r in rows]
    metrics = dict(cues=len(cues), display_gap=summary(gaps), gaps_over_9s=sum(g >= 9 for g in gaps),
                replay_wav_verified=True if recorded and wav_sha256 else None,
                continuous_gap=summary(active), continuous_gaps_over_9s=sum(g >= 9 for g in active),
                shortest_hold=round(min(holds), 3) if holds else None, delays=groups,
                prefix_paints=sum(bool(p.get("clause")) for p in changes),
                first_paint=round(shown[0], 3), longest_chinese=max(len(lines[1]) for _, lines in cues),
                overflow_cues=sum(p["overflow"] > 0 for p in changes),
                queue_wait=summary(waits),
                processed=report["capture"]["processed_blocks"], backend=report["translation_device"],
                cpu_seconds=round(report["replay_tree_cpu_seconds"], 2),
                checks=checks["checks"])
    if "display_audit" in report:
        metrics["display_audit"] = report["display_audit"]
        metrics["caption_options"] = report["caption_options"]
        if fixed_sample:
            metrics["target_checks"] = caption_targets(paints, waits)
        pages = report["page_paints"]
        metrics["first_page_layout"] = report.get("first_page_layout")
        metrics["page_pattern_sha256"] = page_pattern(pages)
        metrics["pages"] = len(pages)
        if pages:
            metrics["page_hold"] = summary([b["at"] - a["at"] for a, b in zip(pages, pages[1:])])
            metrics["shortest_page_hold"] = (round(min(b["at"] - a["at"]
                                                      for a, b in zip(pages, pages[1:])), 3)
                                             if len(pages) > 1 else None)
            # This measures the last page's first appearance. Individual
            # translated words do not have reliable one-to-one glyph times.
            last = {page["cue"]: page["at"] for page in pages}
            metrics["sentence_last_page"] = summary([
                last[bisect_left(ends, i) + 1] - end
                for i, (word, end) in enumerate(words, 1) if word.endswith((".", "!", "?"))
            ])
            metrics["last_page_wait"] = summary([last[i+1] - r["translated_ready"] for i, r in enumerate(rows)])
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
    clock.add_argument("--reference-version", choices=("1.0.0", "1.1.1"), default="1.0.0")
    single = sub.add_parser("measure", help="Audit an independent recording without the fixed sample's targets.")
    for name in ("wav", "clock", "run", "output"):
        single.add_argument(name, type=Path)
    compare = sub.add_parser("compare")
    for name in ("wav", "clock", "before", "after", "output"):
        compare.add_argument(name, type=Path)
    compare.add_argument("--require-targets", action="store_true",
                         help="Fail the comparison if the new build misses a 1.2.0 classroom target.")
    args = parser.parse_args()
    if args.command == "clock":
        word_clock(args.wav, args.assets, args.output, reference_version=args.reference_version)
        return
    if args.command == "prepare":
        prepare(args.dataset, args.wav)
        return
    with args.wav.open("rb") as stream:
        wav_sha256 = hashlib.file_digest(stream, "sha256").hexdigest()
    word_clock_sha256 = hashlib.sha256(args.clock.read_bytes()).hexdigest()
    words = [json.loads(line) for line in args.clock.read_text("utf8").splitlines()]
    if args.command == "measure":
        import soundfile as sf

        audio = sf.info(args.wav)
        data, _ = measure(args.run, words, fixed_sample=False, wav_sha256=wav_sha256)
        if (audio.samplerate != 16000 or audio.channels != 1
                or (audio.frames + 511) // 512 != data["processed"]):
            raise ValueError("Expected the full 16 kHz mono recording used by this replay")
        with args.output.open("x", encoding="utf8") as out:
            json.dump(dict(wav_sha256=wav_sha256, word_clock_sha256=word_clock_sha256,
                           measurements=data), out, indent=2)
            out.write("\n")
        return
    before, old = measure(args.before, words, wav_sha256=wav_sha256)
    after, new = measure(args.after, words, wav_sha256=wav_sha256)
    paired = {}
    for label in old:
        gains = [a-b for a, b in zip(old[label], new[label], strict=True)]
        paired[label] = dict(earlier_over_1s=sum(g > 1 for g in gains),
                             later_over_1s=sum(g < -1 for g in gains),
                             best_gain=round(max(gains), 3), worst_gain=round(min(gains), 3))
    patterns = [m.get("page_pattern_sha256") for m in (before, after)]
    result = dict(excerpts=EXCERPTS, gap_seconds=GAP, wav_sha256=wav_sha256, word_clock_sha256=word_clock_sha256,
                  same_page_pattern=patterns[0] == patterns[1] if all(patterns) else None,
                  before=before, after=after, paired=paired)
    with args.output.open("x", encoding="utf8") as out:
        json.dump(result, out, indent=2)
        out.write("\n")
    if args.require_targets:
        checks = after.get("target_checks")
        if not checks or not all(checks.values()):
            raise SystemExit(f"Classroom latency targets not met: {checks}")


if __name__ == "__main__":
    main()
