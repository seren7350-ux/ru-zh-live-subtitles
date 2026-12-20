"""Schedule completed translations on Tk's existing poll clock.

Minimum time since insertion is adapted
from LiveTranslate subtitle_window.py (MIT, Copyright 2025 Shiro).
"""
from __future__ import annotations

from collections import deque
from typing import TYPE_CHECKING, Literal
from unicodedata import east_asian_width

from ..caption_options import CaptionOptions

if TYPE_CHECKING:
    from .state import SubtitleEntry

NORMAL_RATE = 6.0
CATCHUP_RATE = 10.0
WAIT_LIMIT = 1.0


def reading_units(text: str) -> float:
    """Count full-width characters as one and narrower characters as half."""
    return sum(1.0 if east_asian_width(c) in ("W", "F") else 0.5 for c in text if not c.isspace())


def reading_seconds(units: float, rate: float, minimum: float = 1.5, *, scroll_screens: float = 1.) -> float:
    """Scale the scroll allowance with the actual distance left to reveal.

    A line that only overflows by one glyph reads much like a static line.
    At a full screen of travel, keep the legacy scrolling budget.
    """
    travel = min(1., max(0., scroll_screens))
    return max(minimum, .15 + .40 * travel + units / (rate + 2. * (1. - travel)))


class ReadingQueue:
    """Own the display cursor only. History and disk writes precede this queue."""

    def __init__(self, *, retain_current: bool = False, options: CaptionOptions | None = None) -> None:
        # Standalone callers may drain until current is empty. The overlay
        # keeps its last cue until replacement or an explicit display reset.
        self.retain_current = retain_current
        self.pending: deque[SubtitleEntry] = deque()
        self.current: SubtitleEntry | None = None
        self.started = 0.0
        self.first_shown_at = 0.0
        self.units = 0.0
        self._scroll_screens = 1.
        self._page_text = ""
        self.options = options or CaptionOptions().for_mode("reading")
        self.paused_at: float | None = None
        self._resumed_at: float | None = None
        self.jump_requested = False
        self.auto_skipped = 0
        self.manual_skipped = 0

    @property
    def paused(self) -> bool:
        return self.paused_at is not None

    def set_paused(self, value: bool, now: float) -> None:
        if value and self.paused_at is None:
            self.paused_at = now
            self.jump_requested = False
        elif not value and self.paused_at is not None:
            self.started += max(0., now - self.paused_at)
            self.paused_at = None
            # Give the user a chance to continue from their frozen position.
            # Voluntary pauses must not immediately trigger a live jump.
            self._resumed_at = now

    def wait_seconds(self, now: float) -> float:
        return max(0., now - self.pending[0].received_at) if self.pending else 0.

    def update_page(self, text: str, now: float, scroll_screens: float = 1.) -> None:
        """Give newly exposed text after a resize its own reading budget."""
        self._scroll_screens = scroll_screens
        if text != self._page_text:
            self._page_text = text
            self.units = reading_units(text)
            self.started = self.paused_at if self.paused_at is not None else now

    def _active_wait(self, now: float) -> float:
        wait = self.wait_seconds(now)
        if self._resumed_at is not None:
            wait = min(wait, max(0., now - self._resumed_at))
        return wait

    def hold(self, now: float, *, more_pages: bool = False) -> float:
        opt = self.options
        wait = self._active_wait(now) if opt.adaptive else 0.
        if opt.paginated:
            # A static page exposes all its characters at once, without a
            # scroll lead-in or tail. Each page gets its own minimum hold.
            if opt.mode == "live":
                # The unseen remainder of *this* cue also costs reading time.
                # Leave room for it before a short follow-up gets queued.
                if wait >= 1.:
                    return max(opt.min_hold, self.units / (13. if wait < 2. else 15.))
                if opt.adaptive and more_pages:
                    return max(opt.min_hold, .15 + self.units / 10.)
                return max(opt.min_hold, .30 + self.units / 9.)
            rate = 8. if wait < 1 else 10. if wait < 2 else 12.
            return max(opt.min_hold, .30 + self.units / rate)
        rate = NORMAL_RATE if wait < 1 else 8. if wait < 2 else CATCHUP_RATE
        return reading_seconds(self.units, rate, opt.min_hold, scroll_screens=self._scroll_screens)

    def decision(self, now: float, *, more_pages: bool, finished: bool) -> Literal[
        "hold", "turn", "next", "catchup", "jump"
    ]:
        if self.paused:
            return "hold"
        if self.jump_requested and self.pending:
            return "jump"
        if self.current is None:
            return "next" if self.pending else "hold"
        elapsed = now - self.started
        opt = self.options
        if elapsed < opt.min_hold:
            return "hold"
        if (self.pending and opt.mode == "live" and opt.adaptive
                and self._active_wait(now) >= opt.catchup_after):
            return "catchup"
        if not finished or elapsed < self.hold(now, more_pages=more_pages):
            return "hold"
        if more_pages:
            return "turn"
        return "next" if self.pending else "hold"

    def promote(self, now: float, action: str) -> SubtitleEntry:
        if action == "jump":
            self.manual_skipped += len(self.pending) - 1
            self.current = self.pending.pop()
            self.pending.clear()
        else:
            if action == "catchup":
                threshold = self.options.catchup_after
                latest_only = self._active_wait(now) >= threshold + 2.
                while len(self.pending) > 1 and (latest_only or self._active_wait(now) >= threshold):
                    self.pending.popleft()
                    self.auto_skipped += 1
            self.current = self.pending.popleft()
        self.jump_requested = False
        self._page_text = self.current.chinese_text
        self.units = reading_units(self._page_text)
        self.started = self.first_shown_at = now
        return self.current

    def advance(self, now: float, *, in_progress: bool = False) -> SubtitleEntry | None:
        """Promote at most one cue per paint, even after a stalled Tk callback."""
        elapsed = now - self.started
        if self.paused:
            return None
        if not self.pending:
            if self.retain_current:
                return None
            expiry = 15.0 if in_progress else 3.0
            if self.current and elapsed >= reading_seconds(self.units, NORMAL_RATE) + expiry:
                self.current = None
            return None
        action = self.decision(now, more_pages=False, finished=True)
        if action == "hold":
            return None
        return self.promote(now, action)
