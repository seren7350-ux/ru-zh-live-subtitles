"""Explicit ASR backend selection without silent fallback."""

from __future__ import annotations

from typing import Any
from pathlib import Path

from ..config import (
    DEFAULT_ASR_BACKEND,
    ASR_BACKENDS,
    GIGAAM_INT8_BACKEND,
    GIGAAM_MULTILINGUAL_BACKEND,
    LEGACY_ASR_MODEL,
    LEGACY_GIGAAM_ONNX_BACKEND,
)
from .base import ModelLoadError, SpeechRecognizer
from ..model_assets import default_int8_asr_directory
from .gigaam_multilingual_ctc import GigaAMMultilingualCtcRecognizer
from .gigaam_onnx import GigaAMOnnxRecognizer


def create_recognizer(
    *,
    backend: str = DEFAULT_ASR_BACKEND,
    model_name: str | None = None,
    provider: str = "cpu",
    **kwargs: Any,
) -> SpeechRecognizer:
    """Create exactly the selected backend; never fall back to another model."""

    if backend == GIGAAM_MULTILINGUAL_BACKEND:
        return GigaAMMultilingualCtcRecognizer(
            model_name=model_name or GigaAMMultilingualCtcRecognizer.model_id,
            provider=provider,
            **kwargs,
        )
    if backend == GIGAAM_INT8_BACKEND:
        if provider.casefold() not in {"cpu", "cpuexecutionprovider"}:
            raise ModelLoadError("GigaAM RNNT INT8 requires the CPU provider.")
        return GigaAMOnnxRecognizer(model_name=LEGACY_ASR_MODEL, provider="CPUExecutionProvider",
                                    int8_directory=Path(model_name) if model_name else default_int8_asr_directory(),
                                    **kwargs)
    if backend == LEGACY_GIGAAM_ONNX_BACKEND:
        provider_aliases = {
            "cpu": "CPUExecutionProvider",
            "cuda": "CUDAExecutionProvider",
        }
        legacy_provider = provider_aliases.get(provider.casefold(), provider)
        return GigaAMOnnxRecognizer(
            model_name=model_name or LEGACY_ASR_MODEL,
            provider=legacy_provider,
            **kwargs,
        )
    raise ModelLoadError(
        f"Unknown ASR backend {backend!r}. Select one of {', '.join(ASR_BACKENDS)}."
    )
