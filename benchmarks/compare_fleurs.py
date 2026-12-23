"""Pair two evaluate_release reports on the fixed 343-recording Russian FLEURS set."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

from sacrebleu import corpus_chrf


def development(index, identifier):
    # The original 24 examples were already used in earlier development.
    digest = hashlib.sha256(str(identifier).encode("utf8")).digest()
    return index < 24 or digest[0] < 50


def _summary(pairs):
    left, right = zip(*pairs)
    words = sum(a["words"] for a in left)
    refs = [[a["reference"] for a in left]]

    def measure(rows):
        edits = sum(a["edits"] for a in rows)
        text = [a["translation"] for a in rows]
        return dict(edits=edits, wer=edits / words, chrF=corpus_chrf(text, refs).score,
                    segments=sum(a["segments"] for a in rows))

    return dict(samples=len(pairs), words=words,
                asr_changes=sum(a["recognized_sha256"] != b["recognized_sha256"] for a, b in pairs),
                translation_changes=sum(a["translation"] != b["translation"] for a, b in pairs),
                before=measure(left), after=measure(right))


def compare(before, after):
    for key in ("manifest_sha256", "smart_segments", "valley_window_blocks"):
        if before[key] != after[key]:
            raise ValueError(f"Mismatched {key}")
    pairs = list(zip(before["fleurs"], after["fleurs"], strict=True))
    if len(pairs) != 343 or len({a["id"] for a, _ in pairs}) != len(pairs):
        raise ValueError("Expected the complete set of distinct prompts")
    devices = {row["translation_device"] for pair in pairs for row in pair}
    if len(devices) != 1:
        raise ValueError("Mixed translation devices")
    dev, held = [], []
    for i, (a, b) in enumerate(pairs):
        if any(a[k] != b[k] for k in ("id", "reference", "audio_seconds", "words")):
            raise ValueError(f"Recording or reference differs at index {i}")
        if not a["translation"].strip() or not b["translation"].strip():
            raise ValueError(f"Missing translation at index {i}")
        (dev if development(i, a["id"]) else held).append((a, b))
    if len(dev) != 87:
        raise ValueError("Unexpected FLEURS selection or ordering")
    return dict(versions=[before["version"], after["version"]], device=devices.pop(),
                manifest_sha256=before["manifest_sha256"],
                all=_summary(pairs), development=_summary(dev), holdout=_summary(held))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("before", type=Path)
    parser.add_argument("after", type=Path)
    args = parser.parse_args()
    print(json.dumps(compare(json.loads(args.before.read_bytes()), json.loads(args.after.read_bytes())), indent=2))


if __name__ == "__main__":
    main()
