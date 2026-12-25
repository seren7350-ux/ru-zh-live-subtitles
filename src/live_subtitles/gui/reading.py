"""Pace static Chinese pages on Tk's existing poll clock.

Minimum time since insertion is adapted from LiveTranslate subtitle_window.py
(MIT, Copyright 2025 Shiro).
"""
from __future__ import annotations

from collections import deque
from math import exp, isfinite
from typing import TYPE_CHECKING
from unicodedata import east_asian_width

if TYPE_CHECKING:
    from .state import SubtitleEntry

MIN_HOLD = 1.5
MAX_READING_RATE = 15.
MAX_PENDING = 24
_BASE_RATE = 4.
_MIN_ADDITION_GAP = .55


def reading_units(text: str) -> float:
    """Count full-width characters as one and narrower characters as half."""
    return sum(1.0 if east_asian_width(c) in ("W", "F") else 0.5 for c in text if not c.isspace())


class ReadingQueue:
    """One current translation and a bounded FIFO. Never abandon a current page."""

    def __init__(self) -> None:
        # A visible clause may still be waiting for its own completion.
        # That translation already occupies the screen, not a backlog slot.
        self.pending: deque[SubtitleEntry] = deque(maxlen=MAX_PENDING + 1)
        self.current: SubtitleEntry | None = None
        # A streamed clause may occupy idle display time only. The prefix
        # itself never enters the FIFO. Its matching final still does.
        self.leading: SubtitleEntry | None = None
        self.leading_since: float | None = None
        self.started = 0.
        self.units = 0.
        self._page_text = ""
        self._retained = 0.
        self._rate = _BASE_RATE
        self.target_units = 0.
        self.skipped = 0

    def _observe_speech(self, entry: SubtitleEntry) -> None:
        start, end = entry.start_seconds, entry.end_seconds
        if start is not None and end is not None and isfinite(end - start) and end > start:
            # Sample the source audio clock, never the bursty delivery clock.
            # Weight by speech time so a single short interjection, a pause or
            # an unusually verbose translation cannot set the next cadence.
            duration = end - start
            units = reading_units(entry.chinese_text)
            words = len(entry.russian_text.split())
            # Blend the actual target load with the same rough Chinese
            # expansion estimate used to reserve space for early clauses.
            load = .65 * units + .35 * 2.5 * words if words else units
            rate = min(8., max(2., load / duration))
            weight = 1. - exp(-min(duration, 6.) / 19.)
            self._rate += weight * (rate - self._rate)

    def append(self, entry: SubtitleEntry) -> None:
        self._observe_speech(entry)
        # Absorb normal bursts in order. Only shed unpainted items at the
        # memory ceiling or when a sustained deficit is tens of seconds old.
        active = int(bool(self.leading and self.pending and self.pending[0].index == self.leading.index))
        while (len(self.pending) - active >= MAX_PENDING or
               len(self.pending) - active >= 12 and entry.received_at - self.pending[active].received_at >= 25.):
            del self.pending[active]
            self.skipped += 1
        self.pending.append(entry)

    def wait_seconds(self, now: float) -> float:
        return max(0., now - self.pending[0].received_at) if self.pending else 0.

    def update_page(self, text: str, now: float, *, painted: bool = False,
                    retained: str = "", since: float = 0.) -> None:
        """A turn, even to identical text, and a reflow exposing new text get a fresh budget."""
        if painted or text != self._page_text:
            self._page_text = text
            self.units = reading_units(text)
            self.started = now
            if retained and text == retained:
                # The next indivisible term needs its own physical page.
                # Confirmation alone did not change any visible character.
                self.started = since
                self._retained = 0.
                return
            # An in-place addition can only credit text that was already
            # visible and is still present, at most at the old catch-up rate.
            self._retained = (min(reading_units(retained), MAX_READING_RATE * max(0., now - since))
                              if retained and text.startswith(retained) else 0.)

    @property
    def pace(self) -> float:
        """Time scale for the recent delivery load in units per spoken second."""
        return (_BASE_RATE / self._rate) ** .4

    def expansion_due(self, now: float, since: float, units: float, *, busy: bool) -> bool:
        # An addition keeps the entire first part visible. It never removes
        # a word and is followed by a fresh, full-page reading budget.
        entry = self.pending[0] if self.leading else self.current
        assert entry is not None
        if self.leading:
            delay = min(1.25, .45 + units / 18.) * self.pace
            budget = _MIN_ADDITION_GAP
        else:
            delay = min(2.25, (.4 + units / 9.) * self.pace)
            # Use less of the available reading time if translation
            # already consumed most of the source-to-screen budget.
            budget = max(.85, 2.35 - (entry.chinese_latency_seconds or 0.))
        return (now - since >= _MIN_ADDITION_GAP
                and (busy or now - since >= delay or now - entry.received_at >= budget))

    def hold(self, now: float, *, more_pages: bool = False) -> float:
        # Spend available slack on a readable rhythm. Only the extra time
        # above the original 1.5 s and 15 units/s limits is negotiable.
        wait = self.wait_seconds(now)
        extra = max(0, len(self.pending) - 1)
        pressure = min(1., wait / (.6 if more_pages else 1.15) + .5 * extra)
        remaining = self.units - self._retained
        floor = max(MIN_HOLD, remaining / MAX_READING_RATE)
        preferred = max(.2 + remaining / 10., min(2.2, .2 + remaining / 6.)) * self.pace
        if self._retained:
            # A second rapid replacement immediately after an addition is
            # particularly disruptive. Keep the completed thought together.
            settle = min(.5 + self.units / 10., 1.65 + self.pace, .8 + remaining / 7.)
            floor = max(floor, settle - .35 * max(0., wait - 1.) - .2 * extra)
        if more_pages and self.current:
            age = max(0., self.started - self.current.received_at)
            pressure = min(1., pressure + age / 2.)
            preferred = max(.15 + self.units / 10. * self.pace, min(2.25 * self.pace, .6 + self.units / 8.5))
        return floor + max(0., preferred - floor) * (1. - pressure)

    def due(self, now: float, *, more_pages: bool = False) -> bool:
        return self.current is None or now - self.started >= self.hold(now, more_pages=more_pages)

    def advance(self, now: float, *, incoming: bool = False) -> SubtitleEntry | None:
        """Promote at most one translation. Silence and Stop retain the final pair."""
        if not self.pending or (self.leading is None and not self.due(now)):
            return None
        early = self.leading is not None
        self.leading = None
        self.leading_since = None
        self.current = self.pending.popleft()
        # Freeze the optional split for this cue only. Avoid an extra stage
        # after an early clause, in a burst, or when upstream is already late.
        latency = self.current.chinese_latency_seconds or 0.
        self.target_units = 0.
        if not early and not self.pending and not incoming and now - self.current.received_at < .5 and latency < 4.:
            self.target_units = 14. + (self._rate - _BASE_RATE)
        self.update_page(self.current.chinese_text, now, painted=True)
        return self.current
