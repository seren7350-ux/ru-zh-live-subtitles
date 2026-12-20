"""Pair two text evaluations. Only apply semantic labels to the exact outputs reviewed."""
from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path

from evaluate_computing import cases, CORPUS, Scores, SPLITS


def fingerprint(rows: list[dict]) -> str:
    text = "".join(row["id"] + "\t" + row["zh"] + "\n" for row in rows)
    return hashlib.sha256(text.encode()).hexdigest()


def review_counts(review: dict, version: str, rows: list[dict], corpus_hash: str) -> dict:
    if (corpus_hash != review["source_sha256"]
            or review["output_sha256"].get(version) != fingerprint(rows)):
        raise ValueError(f"Review is not for these {version} translations. Review new outputs separately.")
    ids = {row["id"] for row in rows}
    labels = {}
    for name in ("decision", "object", "addition", "omission", "uncertain"):
        labels[name] = set(review["both"].get(name, {})) | set(review[version].get(name, {}))
        if not labels[name] <= ids:
            raise ValueError(f"Unknown example in review: {name}")
    labels["severe"] = labels["decision"] | labels["object"]
    return {"reviewed": len(rows), **{key: len(values) for key, values in labels.items()}}


def summarize(report: dict, split: str, review: dict | None) -> dict:
    path = CORPUS / f"{split}.tsv"
    data = report["splits"][split]
    rows = data["rows"]
    digest = hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
    if data["sha256"] != digest:
        raise ValueError(f"Reference changed: {split}")
    total, follow = Scores(), Scores()
    for item, row in zip(cases(path), rows, strict=True):
        if row["id"] != item.id or not row["zh"].strip():
            raise ValueError(f"Missing, empty or reordered output: {item.id}")
        detail = total.add(item, row["zh"])
        if any(row[key] != values for key, values in detail.items()):
            raise ValueError(f"Stale scoring at {item.id}")
        if item.follows:
            follow.add(item, row["zh"])
    if data["scores"] != total.report() or data["continuations"] != follow.report():
        raise ValueError("Inconsistent aggregate metrics")
    result = {"scores": data["scores"], "continuation_chrf": data["continuations"]["chrf"],
              "input_sha256": digest, "output_sha256": fingerprint(rows),
              "ms": data["ms"], "term_ms": data["term_ms"]}
    if review is not None and split == "holdout":
        result["semantic_review"] = review_counts(review, report["version"], rows, digest)
    return result


def compare(before: dict, after: dict, splits: list[str], review: dict | None = None) -> dict:
    if any(before[key] != after[key] for key in ("model", "device")):
        raise ValueError("Compare the same model and device")
    if review is not None and "holdout" not in splits:
        raise ValueError("This review applies only to holdout")
    result = {key: before[key] for key in ("model", "device")}
    for split in splits:
        pair = {name: summarize(report, split, review)
                for name, report in (("before", before), ("after", after))}
        stats = Counter()
        for a, b in zip(before["splits"][split]["rows"], after["splits"][split]["rows"], strict=True):
            stats["changed_cues"] += int(a["zh"] != b["zh"])
            stats["recovered_labels"] += sum((Counter(a["missing"]) - Counter(b["missing"])).values())
            stats["lost_labels"] += sum((Counter(b["missing"]) - Counter(a["missing"])).values())
        pair["paired"] = dict(stats)
        result[split] = pair
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("before", "after", "output"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--split", nargs="+", choices=SPLITS, default=["dev", "tune"])
    parser.add_argument("--review", type=Path,
                        help="Optional annotations for the frozen holdout outputs. Fails on any drift.")
    args = parser.parse_args()

    def load(path):
        return json.loads(path.read_text(encoding="utf8"))

    result = compare(load(args.before), load(args.after), args.split, load(args.review) if args.review else None)
    with args.output.open("x", encoding="utf8") as out:
        json.dump(result, out, ensure_ascii=False, indent=2)
        out.write("\n")


if __name__ == "__main__":
    main()
