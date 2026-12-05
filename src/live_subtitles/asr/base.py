"""Backend-neutral speech-recognizer contract and result types."""

from dataclasses import dataclass
from pathlib import Path
from typing import Protocol, runtime_checkable

import numpy as np


class AsrError(RuntimeError):
    """Base class for user-facing ASR errors from any backend."""


class InvalidAudioFileError(AsrError):
    """Raised when the requested input is not a readable audio file."""


class ProviderUnavailableError(AsrError):
    """Raised when a requested runtime provider is unavailable."""


class ModelLoadError(AsrError):
    """Raised when an ASR backend cannot load its selected model."""


class AudioTranscriptionError(AsrError):
    """Raised when an ASR backend cannot recognize the input audio."""


def mono_float_samples(samples: np.ndarray, sample_rate: int) -> np.ndarray:
    """Validate mono floating-point input and preserve the capture's float32 precision."""

    if not isinstance(sample_rate, (int, np.integer)) or sample_rate <= 0:
        raise InvalidAudioFileError("Sample rate must be a positive integer.")
    values = np.asarray(samples)
    if values.ndim != 1 or values.dtype.kind != "f":
        raise InvalidAudioFileError("Expected one-dimensional floating-point mono samples.")
    values = np.ascontiguousarray(values, dtype=np.float32)
    if not np.isfinite(values).all():
        raise InvalidAudioFileError("Audio samples must be finite.")
    return values


@runtime_checkable
class SampleSpeechRecognizer(Protocol):
    """Optional fast path for completed VAD segments already in memory."""

    def transcribe_samples(self, samples: np.ndarray, sample_rate: int = 16_000) -> str:
        ...


@dataclass(frozen=True)
class RecognitionMetrics:
    """Timing values shared by short-file ASR backends."""

    audio_duration_seconds: float
    model_load_seconds: float
    recognition_seconds: float
    rtf: float | None


@runtime_checkable
class SpeechRecognizer(Protocol):
    """Lifecycle required by file and live-segment pipelines."""

    model_name: str
    provider: str
    model_load_count: int
    last_metrics: RecognitionMetrics | None

    @property
    def model_load_seconds(self) -> float:
        """Return the one-time backend/model preparation duration."""
        ...

    def prepare(self) -> float:
        """Prepare the backend without opening or recognizing audio."""
        ...

    def transcribe_file(self, path: Path) -> str:
        """Recognize one local audio file and return text."""
        ...
