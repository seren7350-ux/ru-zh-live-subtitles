"""Schedule completed translations on Tk's existing poll clock.

Minimum time since insertion is adapted
from LiveTranslate subtitle_window.py (MIT, Copyright 2025 Shiro).
"""
from __future__ import annotations

from collections import deque
from typing import TYPE_CHECKING
from unicodedata import east_asian_width

if TYPE_CHECKING:
    from .state import SubtitleEntry

NORMAL_RATE = 6.0
CATCHUP_RATE = 10.0
WAIT_LIMIT = 1.25


def reading_units(text: str) -> float:
    """Count full-width characters as one and narrower characters as half."""
    return sum(1.0 if east_asian_width(c) in ("W", "F") else 0.5 for c in text if not c.isspace())


def reading_seconds(units: float, rate: float) -> float:
    return max(1.5, 0.55 + units / rate)


class ReadingQueue:
    def __init__(self, *, retain_current: bool = False) -> None:
        # Standalone callers may drain until current is empty. The overlay
        # keeps its last cue until replacement or an explicit display reset.
        self.retain_current = retain_current
        self.pending: deque[SubtitleEntry] = deque()
        self.current: SubtitleEntry | None = None
        self.started = 0.0
        self.units = 0.0

    def hold(self, now: float) -> float:
        waiting = self.pending and now - self.pending[0].received_at >= WAIT_LIMIT
        return reading_seconds(self.units, CATCHUP_RATE if waiting else NORMAL_RATE)

    def advance(self, now: float, *, in_progress: bool = False) -> SubtitleEntry | None:
        """Promote at most one cue per paint, even after a stalled Tk callback."""
        elapsed = now - self.started
        if not self.pending:
            if self.retain_current:
                return None
            expiry = 15.0 if in_progress else 3.0
            if self.current and elapsed >= reading_seconds(self.units, NORMAL_RATE) + expiry:
                self.current = None
            return None
        if self.current and elapsed < self.hold(now):
            return None
        self.current = self.pending.popleft()
        self.units = reading_units(self.current.chinese_text)
        self.started = now
        return self.current
