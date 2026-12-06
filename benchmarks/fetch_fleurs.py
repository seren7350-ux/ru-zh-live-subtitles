"""Fetch a reproducible small human-read Russian evaluation set with Chinese references.

This opt-in development tool needs soundfile. The subtitle application never
imports it. Only a prefix of the public test archive is streamed.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import re
import tarfile
import urllib.request
from pathlib import Path, PurePosixPath

REVISION = "70bb2e84b976b7e960aa89f1c648e09c59f894dd"
BASE = f"https://huggingface.co/datasets/google/fleurs/resolve/{REVISION}/data"


def read_rows(language: str) -> list[list[str]]:
    with urllib.request.urlopen(f"{BASE}/{language}/test.tsv", timeout=60) as response:
        return [line.split("\t") for line in response.read().decode("utf-8").splitlines()]


def fetch(directory: Path, count: int, archive_path: Path | None = None) -> None:
    import soundfile as sf

    if count < 1:
        raise ValueError("count must be positive")
    russian = {row[1]: row for row in read_rows("ru_ru")}
    chinese = {row[0]: row[2] for row in read_rows("cmn_hans_cn")}
    directory.mkdir(parents=True, exist_ok=False)
    rows = []
    seen = set()
    stream = (archive_path.open("rb") if archive_path is not None else
              urllib.request.urlopen(f"{BASE}/ru_ru/audio/test.tar.gz", timeout=90))
    with stream as response:
        with tarfile.open(fileobj=response, mode="r|gz") as archive:
            for member in archive:
                name = PurePosixPath(member.name).name
                if not member.isfile() or not re.fullmatch(r"[0-9]+\.wav", name):
                    continue
                row = russian[name]
                if row[0] in seen or row[0] not in chinese:
                    continue
                seen.add(row[0])
                with archive.extractfile(member) as audio:
                    samples, rate = sf.read(io.BytesIO(audio.read()), dtype="float32")
                if rate != 16_000 or samples.ndim != 1:
                    raise ValueError(f"Unexpected audio format in {name}")
                path = directory / name
                sf.write(path, samples, rate, subtype="PCM_16")
                rows.append(dict(id=row[0], file=name, ru=row[2], zh=chinese[row[0]],
                                 seconds=len(samples) / rate, gender=row[-1],
                                 sha256=hashlib.sha256(path.read_bytes()).hexdigest()))
                if len(rows) == count:
                    break
    if len(rows) != count:
        raise ValueError(f"Found {len(rows)} aligned unique prompts, expected {count}")
    manifest = dict(dataset="google/fleurs", revision=REVISION, split="test",
                    license="CC-BY-4.0", samples=rows)
    (directory / "manifest.json").write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    print(f"{len(rows)} recordings, {sum(row['seconds'] for row in rows):.2f} seconds")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, help="New directory for the selected recordings")
    parser.add_argument("--count", type=int, default=24)
    parser.add_argument("--archive", type=Path, help="Local pinned Russian test.tar.gz or its sufficient prefix")
    args = parser.parse_args()
    fetch(args.directory, args.count, args.archive)
