"""Replay the independent speech prompts in one continuous Windows GUI session.

Each recording has its own reference. Keep the WAV, logs, SRTs and per-session
directory private. No text from the manifest is passed to the GUI process.
"""
from __future__ import annotations

import argparse
from bisect import bisect_right
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

import numpy as np
import soundfile as sf

from check_classroom_release import audit, milliseconds, read_srt
from compare_asr import words
from evaluate_computing import CORPUS, Scores, contains, ratio
from evaluate_speech import has_phrase, manifest

RATE = 16_000


def assemble(items, clips: Path, wav: Path) -> tuple[list[int], int]:
    """One second between recordings. Boundaries are mid-gap, in samples."""
    edges = [0]
    with wav.open("xb") as stream, sf.SoundFile(
            stream, "w", samplerate=RATE, channels=1, format="WAV", subtype="FLOAT") as out:
        for case, _, _ in items:
            pcm, rate = sf.read(clips / (case.id + ".wav"), dtype="float32")
            if rate != RATE or pcm.ndim != 1 or not 0 < len(pcm) <= 120 * RATE:
                raise ValueError(f"Expected a 0–120 s 16 kHz mono recording for {case.id}")
            out.write(pcm)
            out.write(np.zeros(RATE, dtype="float32"))
            edges.append(out.tell() - RATE // 2)
        out.write(np.zeros(-out.tell() % RATE, dtype="float32"))
        edges[-1] = out.tell()
    return edges, edges[-1] // RATE


def group_cues(cues: list, edges: list[int], row: int) -> list[str]:
    groups: list[list[str]] = [[] for _ in edges[1:]]
    for stamp, lines in cues:
        start, end = (milliseconds(t) * (RATE // 1000) for t in stamp.split(" --> "))
        which = bisect_right(edges, start) - 1
        if not 0 <= which < len(groups) or not start < end <= edges[which + 1]:
            raise ValueError(f"A cue crosses a recording boundary at {stamp}. Inspect the raw SRT.")
        groups[which].append(lines[row])
    return [(" " if row == 0 else "").join(group) for group in groups]


def aligned_errors(reference: list[str], actual: list[str]) -> Counter:
    """Minimum edit count. Break ties by preferring a diagonal alignment."""
    row = [(j, 0, 0, j) for j in range(len(actual) + 1)]
    for i, target in enumerate(reference, 1):
        updated = [(i, 0, i, 0)]
        for j, token in enumerate(actual, 1):
            cost = int(token != target)
            d, s, missing, extra = row[j-1]
            diagonal = d + cost, s + cost, missing, extra
            d, s, missing, extra = row[j]
            deletion = d + 1, s, missing + 1, extra
            d, s, missing, extra = updated[-1]
            insertion = d + 1, s, missing, extra + 1
            updated.append(min(diagonal, deletion, insertion, key=lambda item: item[0]))
        row = updated
    edits, substitutions, deletions, insertions = row[-1]
    return Counter(words=len(reference), edits=edits, substitutions=substitutions,
                   deletions=deletions, insertions=insertions)


def score(items, russian, chinese) -> dict:
    asr: Counter = Counter()
    hits: Counter = Counter()
    total: Counter = Counter()
    mt = Scores()
    for (case, kind, spoken), raw, text in zip(items, russian, chinese, strict=True):
        asr.update(aligned_errors(words(case.ru), words(raw)))
        asr["empty"] += int(not raw)
        if kind == "number":
            # The manifest's first concept may provide an explicit decimal
            # spelling. Do not change the raw transcript or the WER tokenizer.
            alternatives = [spoken] + [s for s in case.terms[0] if s.isdecimal() and s.isascii()]
        elif kind in ("initials", "name"):
            alternatives = [s for s in case.terms[0] if s.isascii()]
        else:
            alternatives = [spoken]
        if alternatives:
            hits[kind] += any(contains(raw, s) if kind in ("initials", "name") else has_phrase(raw, s)
                              for s in alternatives)
            total[kind] += 1
        mt.add(case, text)
    return {"asr": dict(asr, wer=asr["edits"] / asr["words"]),
            "asr_anchors": {k: ratio(hits[k], n) for k, n in total.items()},
            "translation": mt.report(), "missing_translations": sum(not x for x in chinese)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("clips", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--origin", choices=("synthetic", "recorded"), required=True)
    parser.add_argument("--manifest", type=Path, default=CORPUS / "speech.tsv")
    parser.add_argument("--checkout", type=Path, default=Path(__file__).resolve().parents[1],
                        help="Trusted source tree with its version's staged assets and replay script.")
    args = parser.parse_args()
    root = args.checkout.resolve(strict=True)
    stage = root / "output" / "classroom" / "assets"
    if not stage.is_dir():
        stage = root / "output" / "unified-assets"
    items = list(manifest(args.manifest))
    directory = args.output.resolve()
    directory.mkdir(parents=True)
    wav, gui = directory / "input.wav", directory / "gui"
    edges, seconds = assemble(items, args.clips, wav)
    env = dict(os.environ, PYTHONPATH=str(root / "src"), LOCALAPPDATA=str(directory / "user"))
    subprocess.run([sys.executable, root / "benchmarks/replay_gui_incident.py", wav,
                    stage / "vad/silero_vad.onnx", gui, "--seconds", str(seconds), "--resources"],
                   cwd=root, env=env, check=True)
    replay = json.loads((gui / "report.json").read_text(encoding="utf8"))
    checks = audit(gui)
    source, = (gui / "russian").glob("*.srt")
    bilingual, = gui.glob("*.srt")
    report = score(items, group_cues(read_srt(source), edges, 0), group_cues(read_srt(bilingual), edges, 1))
    # A float WAV can contain a wall-clock PEAK chunk. Hash the samples.
    digest = hashlib.sha256()
    for chunk in sf.blocks(wav, blocksize=RATE, dtype="float32"):
        digest.update(chunk.astype("<f4", copy=False).tobytes())
    report.update(origin=args.origin, version=replay["version"], device=replay["translation_device"],
                  seconds=seconds, pcm_f32le_sha256=digest.hexdigest(), complete=checks["passed"],
                  manifest_sha256=hashlib.sha256(args.manifest.read_bytes().replace(b"\r\n", b"\n")).hexdigest(),
                  checks=checks["checks"], loss_counts=checks["loss_counts"], cues=checks["sources"])
    with (directory / "score.json").open("x", encoding="utf8") as stream:
        json.dump(report, stream, ensure_ascii=False, indent=2)
    if not checks["passed"]:
        raise SystemExit(f"Replay failed: {[k for k, v in checks['checks'].items() if not v]}")


if __name__ == "__main__":
    main()
