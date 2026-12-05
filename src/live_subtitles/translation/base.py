"""Minimal translation contract."""

from dataclasses import dataclass
from typing import Protocol


class Translator(Protocol):
    def prepare(self) -> float:
        """Load tokenizer/model once and return total load seconds."""
        ...

    def translate(self, text: str) -> str:
        """Translate one text and return the translated text."""
        ...


@dataclass(frozen=True)
class TranslationMetrics:
    tokenizer_load_seconds: float
    model_load_seconds: float
    total_load_seconds: float
    translation_seconds: float
    input_characters: int
    output_characters: int
    device: str
    dtype: str
    peak_cuda_memory_bytes: int
    first_call: bool
