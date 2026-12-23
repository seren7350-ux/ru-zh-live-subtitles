"""Pace static Chinese pages on Tk's existing poll clock.

Minimum time since insertion is adapted from LiveTranslate subtitle_window.py
(MIT, Copyright 2025 Shiro).
"""
from __future__ import annotations

from collections import deque
from typing import TYPE_CHECKING
from unicodedata import east_asian_width

if TYPE_CHECKING:
    from .state import SubtitleEntry

MIN_HOLD = 1.5
MAX_PENDING = 24


def reading_units(text: str) -> float:
    """Count full-width characters as one and narrower characters as half."""
    return sum(1.0 if east_asian_width(c) in ("W", "F") else 0.5 for c in text if not c.isspace())


class ReadingQueue:
    """One current translation and a bounded FIFO. Never abandon a current page."""

    def __init__(self) -> None:
        self.pending: deque[SubtitleEntry] = deque(maxlen=MAX_PENDING)
        self.current: SubtitleEntry | None = None
        # An in-flight clause may occupy idle display time only. It never
        # enters the FIFO or spends the completed translation's reading time.
        self.leading: SubtitleEntry | None = None
        self.started = 0.
        self.units = 0.
        self._page_text = ""
        self.skipped = 0

    def append(self, entry: SubtitleEntry) -> None:
        # Absorb normal bursts in order. Only shed unpainted items at the
        # memory ceiling or when a sustained deficit is tens of seconds old.
        while (len(self.pending) >= MAX_PENDING or
               len(self.pending) >= 12 and self.wait_seconds(entry.received_at) >= 25.):
            self.pending.popleft()
            self.skipped += 1
        self.pending.append(entry)

    def wait_seconds(self, now: float) -> float:
        return max(0., now - self.pending[0].received_at) if self.pending else 0.

    def update_page(self, text: str, now: float, *, painted: bool = False) -> None:
        """A turn, even to identical text, and a reflow exposing new text get a fresh budget."""
        if painted or text != self._page_text:
            self._page_text = text
            self.units = reading_units(text)
            self.started = now

    def hold(self, now: float, *, more_pages: bool = False) -> float:
        wait = self.wait_seconds(now)
        if wait >= .65:
            return max(MIN_HOLD, self.units / (13. if wait < 1.5 else 15.))
        if more_pages:
            return max(MIN_HOLD, .15 + self.units / 10.)
        return max(MIN_HOLD, .30 + self.units / 9.)

    def due(self, now: float, *, more_pages: bool = False) -> bool:
        return self.current is None or now - self.started >= self.hold(now, more_pages=more_pages)

    def advance(self, now: float) -> SubtitleEntry | None:
        """Promote at most one translation. Silence and Stop retain the final pair."""
        if not self.pending or not self.due(now):
            return None
        self.leading = None
        self.current = self.pending.popleft()
        self.update_page(self.current.chinese_text, now, painted=True)
        return self.current
