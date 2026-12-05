"""Local NLLB inference with the CTranslate2 CPU INT8 runtime."""

from __future__ import annotations

import importlib
import json
import os
from pathlib import Path

from ..model_assets import NLLB_REVISION
from ..runtime_paths import user_model_root
from .nllb_ru_zh import NllbRuZhTranslator
from .t5_ru_zh import (
    InvalidTranslationInputError, TranslationDeviceError, TranslationMetrics, TranslationModelError,
)


def default_ct2_directory() -> Path:
    return user_model_root() / "nllb-ct2-int8" / NLLB_REVISION


class NllbCt2Translator(NllbRuZhTranslator):
    """Share the input and metrics contract with the Transformers adapter."""

    engine = "nllb-ct2"

    def __init__(self, model_name=None, **options):
        super().__init__(str(model_name or default_ct2_directory()), **options)
        if self.requested_device == "cuda":
            raise TranslationDeviceError("The NLLB INT8 adapter requires CPU. Select cpu or auto.")

    def _load(self) -> None:
        if self._model is not None:
            return
        directory = Path(self.model_name).expanduser()
        if not (directory / "model.bin").is_file():
            raise TranslationModelError(
                "Local NLLB INT8 model is missing. Select the converted directory or "
                "prepare it with python -m live_subtitles.translation.convert_nllb."
            )
        started = self._clock()
        try:
            ct2 = importlib.import_module("ctranslate2")
            tokenizers = importlib.import_module("tokenizers")
            tokenizer = tokenizers.Tokenizer.from_file(str(directory / "tokenizer.json"))
            for token in (self.source_language, self.target_language, "</s>"):
                if tokenizer.token_to_id(token) is None:
                    raise ValueError(f"Tokenizer is missing required NLLB token {token}")
            marker = directory / "conversion.json"
            if marker.exists():
                revision = json.loads(marker.read_text(encoding="utf-8"))["source_revision"]
            else:
                revision = "unknown"
            tokenized_at = self._clock()
            model = ct2.Translator(
                str(directory.resolve()), device="cpu", compute_type="int8",
                inter_threads=1, intra_threads=min(4, os.cpu_count() or 1),
            )
        except Exception as exc:
            raise TranslationModelError(f"Unable to load local CTranslate2 NLLB INT8: {exc}") from exc
        loaded_at = self._clock()
        self._tokenizer = tokenizer
        self._model = model
        self.actual_device = "cpu"
        self.dtype = model.compute_type
        self.revision = revision
        self.tokenizer_load_count += 1
        self.model_load_count += 1
        self._tokenizer_load_seconds = tokenized_at - started
        self._model_load_seconds = loaded_at - tokenized_at
        self._total_load_seconds = loaded_at - started

    def translate(self, text: str) -> str:
        text = self._validate_text(text)
        first_call = self._model is None
        self._load()
        started = self._clock()
        try:
            # The upstream tokenizer JSON alone has no runtime source language.
            # Match the Transformers NLLB tokenizer's modern source convention.
            tokens = self._tokenizer.encode(text, add_special_tokens=False).tokens
            source = [self.source_language, *tokens, "</s>"]
            if len(source) > self.max_input_tokens:
                raise InvalidTranslationInputError(
                    f"Translation input has {len(source)} tokens; maximum is {self.max_input_tokens}."
                )
            result = self._model.translate_batch(
                [source], target_prefix=[[self.target_language]], beam_size=self.num_beams,
                max_decoding_length=self.max_new_tokens, max_input_length=0, no_repeat_ngram_size=4,
            )[0]
            hypothesis = result.hypotheses[0]
            if hypothesis[:1] != [self.target_language]:
                raise ValueError("NLLB output did not begin with its requested language token.")
            ids = [self._tokenizer.token_to_id(token) for token in hypothesis[1:]]
            translated = self._tokenizer.decode(ids, skip_special_tokens=True).strip()
        except InvalidTranslationInputError:
            raise
        except Exception as exc:
            raise TranslationModelError(f"Local NLLB INT8 translation failed: {exc}") from exc
        self.last_metrics = TranslationMetrics(
            tokenizer_load_seconds=self.tokenizer_load_seconds,
            model_load_seconds=self.model_load_seconds,
            total_load_seconds=self.total_load_seconds,
            translation_seconds=self._clock() - started,
            input_characters=len(text), output_characters=len(translated),
            device="cpu", dtype=self.dtype, peak_cuda_memory_bytes=0, first_call=first_call,
        )
        return translated
