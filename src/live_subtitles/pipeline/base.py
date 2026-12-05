"""Timing and error types shared by the capture, translation and UI workers."""
from dataclasses import dataclass


class OfflinePipelineError(RuntimeError):
    pass


class PipelineAsrError(OfflinePipelineError):
    pass


class PipelineTranslationError(OfflinePipelineError):
    pass


@dataclass(frozen=True)
class PipelinePrepareMetrics:
    asr_prepare_seconds: float
    translation_prepare_seconds: float
    total_prepare_seconds: float
