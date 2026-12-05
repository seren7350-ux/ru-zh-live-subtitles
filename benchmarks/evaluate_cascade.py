"""Score actual ASR segment hypotheses against independently aligned Chinese FLEURS prompts."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from sacrebleu import corpus_chrf

from live_subtitles.model_assets import configure_offline_environment
from live_subtitles.translation.factory import create_translator


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("asr_report", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--segmentation", choices=("old", "two_thirds"), required=True)
    parser.add_argument("--engine", choices=("nllb", "nllb-ct2"), required=True)
    parser.add_argument("--model")
    parser.add_argument("--beams", type=int, default=1)
    parser.add_argument("--glossary", type=Path)
    args = parser.parse_args()
    if args.output.exists():
        parser.error("Choose a new output path.")
    manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
    report = json.loads(args.asr_report.read_text(encoding="utf-8"))
    hypotheses = report["rows"][args.segmentation]
    if (report["revision"] != manifest["revision"] or report["dataset"] != manifest["dataset"]
            or len(hypotheses) != len(manifest["samples"])):
        raise ValueError("The ASR run and the reference manifest cover different recordings.")
    configure_offline_environment()
    translator = create_translator(args.engine, args.model, "cpu", args.beams, 256, glossary=args.glossary)
    rows = []
    for sample, hypothesis in zip(manifest["samples"], hypotheses):
        if sample["file"] != hypothesis["file"] or sample["sha256"] != hypothesis["sha256"]:
            raise ValueError(f"Recording identity mismatch at {sample['file']}")
        segments = [part["text"].strip() for part in hypothesis["parts"] if part["text"].strip()]
        # Translate each confirmed segment independently, exactly as the app does.
        segmented = "".join(translator.translate(segment) for segment in segments)
        # Diagnostic only: on a known sentence boundary wait for its entire ASR text.
        # One-segment examples have identical inputs and need no duplicate inference.
        joined = translator.translate(" ".join(segments)) if len(segments) > 1 else segmented
        rows.append(dict(file=sample["file"], reference=sample["zh"], segments=len(segments),
                         segmented=segmented, known_sentence_boundary=joined))
    references = [[row["reference"] for row in rows]]
    scores = {key: corpus_chrf([row[key] for row in rows], references).score
              for key in ("segmented", "known_sentence_boundary")}
    result = dict(dataset=manifest["dataset"], revision=manifest["revision"], license=manifest["license"],
                  asr_report=args.asr_report.name, asr=report["model"], segmentation=args.segmentation,
                  translation=args.engine, beams=args.beams, glossary=args.glossary.name if args.glossary else None,
                  chrf=scores, rows=rows)
    with args.output.open("x", encoding="utf-8") as target:
        json.dump(result, target, indent=2, ensure_ascii=False)
        target.write("\n")
    print(json.dumps(scores))


if __name__ == "__main__":
    main()
