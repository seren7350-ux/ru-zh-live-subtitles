"""Probability-driven segmentation independent of any VAD implementation."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class AudioSegment:
    samples: np.ndarray
    start_sample: int
    end_sample: int
    started_at: float
    ended_at: float
    forced_split: bool

    def __post_init__(self) -> None:
        copied = np.array(self.samples, dtype=np.float32, order="C", copy=True)
        copied.setflags(write=False)
        object.__setattr__(self, "samples", copied)

    @property
    def duration_seconds(self) -> float:
        return (self.end_sample - self.start_sample) / 16_000
