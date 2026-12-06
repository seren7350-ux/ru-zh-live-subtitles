"""Confirmed Russian speech passed from the acoustic worker to translation."""
from dataclasses import dataclass


@dataclass(frozen=True)
class ConfirmedSpeech:
    start_sample: int
    end_sample: int
    started_at: float
    ended_at: float
    forced_split: bool
    russian_text: str
    asr_seconds: float

    @property
    def duration_seconds(self) -> float:
        return (self.end_sample - self.start_sample) / 16000
