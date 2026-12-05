"""Compare local engines on the original corpus and the classroom holdout.

Run each configuration in its own process. The reported latency includes tokenization,
generation, decoding and any glossary fallback. Model setup and warmup are separate.
"""

from __future__ import annotations

import argparse
import json
import os
import statistics
import time
from pathlib import Path

from sacrebleu import corpus_chrf

from live_subtitles.translation.benchmark import TranslationSample, load_samples, percentile, terminology_hits
from live_subtitles.translation.factory import create_translator


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--engine", required=True)
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--beams", type=int, default=1)
    parser.add_argument("--glossary", type=Path)
    parser.add_argument("--fleurs-manifest", type=Path, help="Optional aligned Russian/Chinese test prompts")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists():
        parser.error("Output already exists. Choose a new file to preserve earlier results.")
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["TRANSFORMERS_OFFLINE"] = "1"
    model = args.model.resolve(strict=True)
    options = {"glossary": args.glossary} if args.glossary else {}
    translator = create_translator(args.engine, str(model), "cpu", args.beams, 256, **options)
    start = time.perf_counter()
    translator.prepare()
    setup = time.perf_counter() - start
    translator.translate("Начнём занятие.")
    result = {
        "engine": args.engine, "model_directory_name": model.name, "beams": args.beams,
        "glossary": args.glossary.name if args.glossary else None,
        "setup_seconds": round(setup, 4), "corpora": {},
    }
    corpora = {filename: load_samples(Path(__file__).with_name(filename)) for filename in
               ("translation_samples.json", "classroom_translation_holdout.json")}
    if args.fleurs_manifest:
        manifest = json.loads(args.fleurs_manifest.read_text(encoding="utf-8"))
        corpora["fleurs"] = [TranslationSample(row["ru"], row["zh"]) for row in manifest["samples"]]
        result["fleurs_revision"] = manifest["revision"]
    for filename, samples in corpora.items():
        rows = []
        for sample in samples:
            start = time.perf_counter()
            target = translator.translate(sample.source)
            elapsed = time.perf_counter() - start
            hits, total, _ = terminology_hits(target, sample.required_terms)
            rows.append({
                "source": sample.source, "reference": sample.reference, "translation": target,
                "seconds": round(elapsed, 4), "hits": hits, "total": total,
            })
        scores = [row["seconds"] for row in rows]
        score = corpus_chrf([r["translation"] for r in rows], [[r["reference"] for r in rows]])
        result["corpora"][filename] = {
            "chrf": round(score.score, 4), "hits": sum(r["hits"] for r in rows),
            "total": sum(r["total"] for r in rows), "median_seconds": statistics.median(scores),
            "p95_seconds": round(percentile(scores, 95), 4), "rows": rows,
        }
    args.output.parent.mkdir(exist_ok=True, parents=True)
    with args.output.open("x", encoding="utf-8") as output:
        json.dump(result, output, ensure_ascii=False, indent=2)
        output.write("\n")


if __name__ == "__main__":
    main()
