"""Offline domain speech benchmark. Never combine real and synthetic recordings.

A six-column UTF-8 manifest maps safe cue ids to independent 16 kHz mono WAVs.
Detailed reports contain transcripts. Keep them private for private audio.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import csv
import hashlib
import json
from pathlib import Path
import re
import time

import soundfile as sf

from compare_asr import words, distance
from evaluate_computing import Case, CORPUS, Scores, parts, ratio, contains
from replay_lecture import blocks
from live_subtitles.pipeline.unified import UnifiedPipeline
from live_subtitles.realtime.segment_processor import QueuedSegment, SegmentProcessor
from live_subtitles.realtime.vad_model import SileroOnnxVad


def has_phrase(haystack: str, needle: str) -> bool:
    return (" " + " ".join(words(needle)) + " ") in (" " + " ".join(words(haystack)) + " ")


def manifest(path: Path):
    seen = set()
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.reader(stream, delimiter="\t", quoting=csv.QUOTE_NONE)
        if next(reader) != "id kind ru zh spoken terms".split():
            raise ValueError("Unexpected manifest schema")
        for key, kind, ru, zh, spoken, terms in reader:
            case = Case(key, False, ru, zh, tuple(parts(g, "|") for g in parts(terms, ";")), (), ())
            if (not re.fullmatch(r"[a-z0-9_-]+", key) or key in seen or not kind
                    or not words(spoken) or not has_phrase(ru, spoken) or not case.terms
                    or any(not any(contains(zh, t) for t in group) for group in case.terms)):
                raise ValueError(f"Invalid speech annotation {key}")
            seen.add(key)
            yield case, kind, spoken
    if not seen:
        raise ValueError("Empty manifest")


def transcribe(pipeline, vad, audio):
    vad.reset()
    segmenter = pipeline.segmenter(smart_segments=True)
    cues = []
    for start, chunk, length in blocks(audio):
        cues.extend(segmenter.process(chunk, vad.speech_probability(chunk), start / 16000,
                                      valid_samples=length))
    cues.extend(segmenter.flush())
    return cues, segmenter.empty_transcripts


def translate(pipeline, cues):
    processor = SegmentProcessor(pipeline, smart_segments=True, retain_results=False)
    output = []
    for index, cue in enumerate(cues, 1):
        now = time.perf_counter()
        result = processor._process(QueuedSegment(index, cue, now, now))
        if not result.succeeded:
            raise RuntimeError(result.error)
        output.append(result.chinese_text)
    return output


def run(args, pipeline, vad):
    total, hits, canonical = Counter(), Counter(), Counter()
    by_kind = defaultdict(Scores)
    final = Scores()
    joined = Scores()
    reference = Scores()
    rows = []
    edits = n = empty = 0
    device = pipeline.translator.actual_device
    digest = hashlib.sha256()
    for case, kind, spoken in manifest(args.manifest):
        path = args.wav_directory / (case.id + ".wav")
        audio, rate = sf.read(path, dtype="float32")
        if rate != 16000 or audio.ndim != 1 or not 0 < len(audio) <= 16000 * 120:
            raise ValueError(f"Expected 0–120 seconds of mono 16 kHz audio for {case.id}")
        digest.update(audio.tobytes())
        cues, empty_cues = transcribe(pipeline, vad, audio)
        empty += empty_cues
        raw = " ".join(item.russian_text for item in cues)
        d = distance(words(case.ru), words(raw))
        n += len(words(case.ru))
        edits += d
        matched = has_phrase(raw, spoken)
        total[kind] += 1
        hits[kind] += int(matched)
        translated = translate(pipeline, cues)
        zh = "".join(translated)
        details = final.add(case, zh)
        by_kind[kind].add(case, zh)
        row = {"id": case.id, "kind": kind, "seconds": len(audio) / 16000,
               "raw_ru": [item.russian_text for item in cues], "edits": d, "anchor": matched,
               "zh": translated, **details}
        # Whether the *named* acronym survived recognition as its canonical
        # Latin name is different from recognizing every Cyrillic syllable.
        if kind in ("initials", "name"):
            ok = any(contains(raw, name) for name in case.terms[0])
            canonical[kind] += int(ok)
            row["literal_name_in_asr"] = ok
        if args.controls:
            row["joined"] = pipeline.translate_text(raw)[0] if raw else ""
            row["reference_input"] = pipeline.translate_text(case.ru)[0]
            joined.add(case, row["joined"])
            reference.add(case, row["reference_input"])
        if pipeline.translator.actual_device != device:
            raise RuntimeError("Backend changed during evaluation")
        rows.append(row)
    return {
        "origin": args.origin, "device": device, "audio_sha256": digest.hexdigest(),
        "seconds": sum(d["seconds"] for d in rows), "edits": edits, "words": n, "wer": edits / n,
        "empty_transcripts": empty, "empty_samples": sum(not d["raw_ru"] for d in rows),
        "asr_spoken_anchor": {key: ratio(hits[key], count) for key, count in total.items()},
        "asr_literal_name": {key: ratio(canonical[key], total[key]) for key in ("initials", "name")},
        "translation_by_kind": {key: value.report() for key, value in by_kind.items()},
        "end_to_end": final.report(), "joined": joined.report() if args.controls else None,
        "reference_input": reference.report() if args.controls else None, "rows": rows,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("assets", "wav_directory", "output"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--origin", choices=("synthetic", "recorded"), required=True)
    parser.add_argument("--manifest", type=Path, default=CORPUS / "speech.tsv")
    parser.add_argument("--glossary", type=Path)
    parser.add_argument("--controls", action="store_true", help="Also translate gold and joined raw ASR.")
    args = parser.parse_args()
    if args.output.exists():
        parser.error("Choose a new report path")
    pipeline = UnifiedPipeline(args.assets, glossary=args.glossary)
    vad = SileroOnnxVad(args.assets / "vad/silero_vad.onnx")
    try:
        vad.prepare()
        pipeline.prepare()
        report = run(args, pipeline, vad)
    finally:
        pipeline.close()
    with args.output.open("x", encoding="utf8") as out:
        json.dump(report, out, indent=2, ensure_ascii=False)
    print(report["origin"], report["wer"], report["end_to_end"])


if __name__ == "__main__":
    main()
