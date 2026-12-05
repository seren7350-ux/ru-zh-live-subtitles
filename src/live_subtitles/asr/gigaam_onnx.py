"""Lazy onnx-asr wrapper for short GigaAM WAV transcription."""

from __future__ import annotations

import importlib
import os
import time
import warnings
import wave
from pathlib import Path
from typing import Any, Callable

import numpy as np

from ..config import LEGACY_ASR_MODEL, LEGACY_PROVIDER
from .base import (
    AsrError,
    AudioTranscriptionError,
    InvalidAudioFileError,
    ModelLoadError,
    ProviderUnavailableError,
    RecognitionMetrics,
    mono_float_samples,
)


class GigaAMOnnxRecognizer:
    """Recognize short WAV files with one lazily loaded onnx-asr model."""

    def __init__(
        self,
        model_name: str = LEGACY_ASR_MODEL,
        provider: str = LEGACY_PROVIDER,
        *,
        int8_directory: Path | None = None,
        clock: Callable[[], float] = time.perf_counter,
    ) -> None:
        self.model_name = model_name
        self.provider = provider
        self.int8_directory = int8_directory
        self._clock = clock
        self._model: Any | None = None
        self._model_load_seconds = 0.0
        self.model_load_count = 0
        self.last_metrics: RecognitionMetrics | None = None

    @property
    def model_load_seconds(self) -> float:
        return self._model_load_seconds

    def prepare(self) -> float:
        """Load the ASR model without requiring audio; repeated calls are idempotent."""

        self._load_model()
        return self._model_load_seconds

    @staticmethod
    def _validate_wav(path: Path) -> tuple[Path, float]:
        resolved = path.expanduser().resolve()
        if not resolved.exists():
            raise InvalidAudioFileError(f"WAV file does not exist: {resolved}")
        if not resolved.is_file():
            raise InvalidAudioFileError(f"Audio path is not a regular file: {resolved}")
        if resolved.suffix.lower() != ".wav":
            raise InvalidAudioFileError(f"Only .wav files are supported: {resolved}")
        try:
            with wave.open(str(resolved), "rb") as wav_file:
                frame_rate = wav_file.getframerate()
                duration = wav_file.getnframes() / frame_rate if frame_rate > 0 else 0.0
        except (OSError, EOFError, wave.Error) as exc:
            raise InvalidAudioFileError(f"Unable to read WAV metadata from {resolved}: {exc}") from exc
        return resolved, duration

    def _validate_provider(self) -> None:
        try:
            onnxruntime = importlib.import_module("onnxruntime")
            available = list(onnxruntime.get_available_providers())
        except Exception as exc:
            raise ProviderUnavailableError(f"Unable to query ONNX Runtime providers: {exc}") from exc
        if self.provider not in available:
            choices = ", ".join(available) or "none"
            raise ProviderUnavailableError(
                f"ONNX Runtime provider {self.provider!r} is unavailable. Available providers: {choices}."
            )

    def _load_model(self) -> Any:
        if self._model is not None:
            return self._model
        self._validate_provider()
        started = self._clock()
        try:
            onnx_asr = importlib.import_module("onnx_asr")
            if self.int8_directory is None:
                model = onnx_asr.load_model(self.model_name, providers=[self.provider])
            else:
                ort = importlib.import_module("onnxruntime")
                options = ort.SessionOptions()
                options.intra_op_num_threads = min(4, os.cpu_count() or 1)
                options.inter_op_num_threads = 1
                manager_type = importlib.import_module("onnx_asr.loader").Manager
                manager = manager_type(sess_options=options, providers=[self.provider])
                model = manager.create_asr(self.model_name, self.int8_directory.resolve(strict=True),
                                           quantization="int8", offline=True)
        except Exception as exc:
            raise ModelLoadError(
                f"Unable to load ASR model {self.model_name!r} with provider {self.provider!r}: {exc}"
            ) from exc
        self._model_load_seconds = self._clock() - started
        self._model = model
        self.model_load_count += 1
        return model

    def transcribe_file(self, path: Path) -> str:
        resolved, audio_duration = self._validate_wav(path)
        return self._transcribe(resolved, audio_duration)

    def transcribe_samples(self, samples: np.ndarray, sample_rate: int = 16_000) -> str:
        values = mono_float_samples(samples, sample_rate)
        return self._transcribe(values, values.size / sample_rate, sample_rate=sample_rate)

    def _transcribe(
        self, audio: Path | np.ndarray, audio_duration: float, *, sample_rate: int = 16_000
    ) -> str:
        model = self._load_model()
        started = self._clock()
        try:
            if isinstance(audio, Path):
                raw_result = model.recognize(audio)
            else:
                raw_result = model.recognize(audio, sample_rate=sample_rate) if audio.size else ""
        except Exception as exc:
            source = audio.name if isinstance(audio, Path) else "speech segment"
            raise AudioTranscriptionError(f"Unable to recognize audio from {source!r}: {exc}") from exc
        recognition_seconds = self._clock() - started
        rtf = recognition_seconds / audio_duration if audio_duration > 0 else None
        self.last_metrics = RecognitionMetrics(
            audio_duration_seconds=audio_duration,
            model_load_seconds=self._model_load_seconds,
            recognition_seconds=recognition_seconds,
            rtf=rtf,
        )
        text = "" if raw_result is None else str(raw_result).strip()
        if not text:
            warnings.warn("The ASR model returned an empty transcription.", RuntimeWarning, stacklevel=2)
        return text
