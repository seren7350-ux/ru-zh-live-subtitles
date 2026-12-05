"""Convert the installed, pinned NLLB snapshot to a separate local INT8 directory."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from ..model_assets import MODEL_SPECS, NLLB_MODEL_ID, NLLB_REVISION, resolve_model_snapshot
from .nllb_ct2 import default_ct2_directory


def convert(output: Path) -> Path:
    output = output.expanduser().resolve()
    if output.exists():
        raise FileExistsError(f"Choose a new directory to preserve the existing asset: {output}")
    spec = next(spec for spec in MODEL_SPECS if spec.model_id == NLLB_MODEL_ID)
    snapshot = resolve_model_snapshot(spec)
    if output.is_relative_to(snapshot.resolve()):
        raise ValueError("Choose a destination outside the source snapshot.")
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["TRANSFORMERS_OFFLINE"] = "1"
    import ctranslate2
    from ctranslate2.converters import TransformersConverter

    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".nllb-conversion-", dir=output.parent) as work:
        staging = Path(work) / "converted"
        converter = TransformersConverter(str(snapshot), copy_files=["tokenizer.json"])
        converter.convert(str(staging), quantization="int8")
        metadata = dict(source=NLLB_MODEL_ID, source_revision=NLLB_REVISION,
                        quantization="int8", ctranslate2=ctranslate2.__version__,
                        license="CC-BY-NC-4.0")
        (staging / "conversion.json").write_text(
            json.dumps(metadata, indent=2) + "\n", encoding="utf-8"
        )
        (staging / "ATTRIBUTION.txt").write_text(
            "NLLB-200 distilled 600M, Meta AI. Converted to INT8 with CTranslate2.\n"
            f"https://huggingface.co/{NLLB_MODEL_ID}/tree/{NLLB_REVISION}\n"
            "Creative Commons Attribution-NonCommercial 4.0 International\n"
            "https://creativecommons.org/licenses/by-nc/4.0/\n", encoding="utf-8",
        )
        staging.rename(output)
    return output


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=default_ct2_directory())
    print(convert(parser.parse_args().output))
