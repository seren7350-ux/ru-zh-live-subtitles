"""Renderer-independent state for paginated and progressively revealed captions."""
from __future__ import annotations

from abc import ABC, abstractmethod
from functools import lru_cache
from typing import Callable

from ..caption_options import CaptionOptions
from .pagination import Page, opening_end, paginate
from .reading import reading_units
from .state import DEFAULT_CHINESE_COLOR, DEFAULT_OUTLINE_COLOR, DEFAULT_RUSSIAN_COLOR

_SINGLE_LINE_RATIO = .8


def single_line_text(text: str) -> str:
    """Keep complete text while removing embedded line and paragraph breaks."""

    return " ".join(text.split())


def _estimated_units(text: str, source_words: int) -> int:
    # Allow punctuation and at least five more glyphs after the clause.
    return max(round(2.5 * source_words) + 2, round(reading_units(text)) + 5)


class CaptionFlow(ABC):
    """Keep reading anchors, reserved clauses and timing identical across renderers."""

    PADDING: int = 6
    SPEED = 42.0
    PAUSE = 1.2

    def __init__(self, clock: Callable[[], float]) -> None:
        self._clock = clock
        self._source_started = 0.
        self._texts = ("", "")
        self._cue_ids = (0, 0)
        self._reserved_units = 0
        self._clause_end = 0
        self._opening = 0
        self._opening_target = 0.
        self._resume: tuple[int, int, int] | None = None
        self._visible = ["", "", ""]
        self._options = CaptionOptions()
        self._pages: tuple[Page, ...] = ()
        self.page_index = 0
        self._anchor = 0
        self._page_key: tuple[object, ...] | None = None
        self._requested_sizes = (20, 34)
        self.effective_russian_font_size = 20
        self.effective_chinese_font_size = 34
        self._show_russian = False
        self._text_opacity = 1.0
        self._text_outline = False
        self._text_colors = (DEFAULT_RUSSIAN_COLOR, DEFAULT_CHINESE_COLOR, DEFAULT_CHINESE_COLOR)
        self._outline_color = DEFAULT_OUTLINE_COLOR
        self._signature: tuple[object, ...] | None = None
        self._size = (0, 0)

    @property
    def _row_count(self) -> int:
        return 3

    @abstractmethod
    def _layout(self) -> None: ...

    @abstractmethod
    def _caption_width(self, text: str) -> int: ...

    @abstractmethod
    def _update_rows(self, changed: tuple[int, ...] | list[int]) -> None: ...

    def render_lines(
        self,
        russian: str,
        chinese: str,
        *,
        cue_ids: tuple[int, int],
        show_russian: bool,
        russian_font_size: int,
        chinese_font_size: int,
        text_opacity: float = 1.0,
        text_outline: bool = False,
        text_color: str | None = None,
        outline_color: str = DEFAULT_OUTLINE_COLOR,
        options: CaptionOptions | None = None,
        leading_words: int = 0,
        target_units: float = 0.,
    ) -> bool:
        options = options or CaptionOptions()
        texts = (single_line_text(russian) if show_russian else "", single_line_text(chinese))
        cue_ids = (cue_ids[0] if show_russian else 0, cue_ids[1])
        sizes = (int(russian_font_size), int(chinese_font_size))
        style = (show_russian, sizes, text_opacity, text_outline, text_color, outline_color, options.layout)
        signature = (cue_ids, texts, style, bool(leading_words))
        if signature == self._signature:
            return False
        fit = (self._signature is None or show_russian != self._show_russian
               or sizes != self._requested_sizes or text_outline != self._text_outline
               or options.layout != self._options.layout)
        restyle = self._signature is None or self._signature[2] != style
        self._signature = signature
        changed = [i for i in range(2) if (texts[i], cue_ids[i]) != (self._texts[i], self._cue_ids[i])]
        if bool(leading_words) != (self._resume is not None) and 1 not in changed:
            changed.append(1)
        if 1 in changed:
            self._anchor = 0
            self._page_key = None
            # Decide once, on arrival. A repaint, resize or changing queue
            # pressure can never hide a suffix that has already appeared.
            self._opening = 0
            self._opening_target = (target_units if not leading_words and self._resume is None
                                    and cue_ids[1] != self._cue_ids[1] else 0.)
            if leading_words:
                if self._resume is None:
                    self._resume = (self._cue_ids[1], self._reserved_units, self._clause_end)
                self._reserved_units = min(100, _estimated_units(texts[1], leading_words))
                self._clause_end = len(texts[1])
            else:
                if self._resume and cue_ids[1] and cue_ids[1] == self._resume[0]:
                    # A failed clause can only return to a completed final
                    # page. Its last character remains valid after a resize.
                    self._anchor = max(0, len(texts[1]) - 1)
                    self._reserved_units, self._clause_end = self._resume[1:]
                elif cue_ids[1] != self._cue_ids[1] or not texts[1].startswith(self._texts[1]):
                    self._reserved_units = self._clause_end = 0
                self._resume = None
        if 0 in changed and (cue_ids[0] != self._cue_ids[0] or not texts[0].startswith(self._texts[0] + " ")):
            self._source_started = self._clock()
        self._texts = texts
        self._visible[0] = texts[0]
        self._options = options
        self._cue_ids = cue_ids
        self._show_russian = show_russian
        self._text_opacity = min(1.0, max(0.0, float(text_opacity)))
        self._text_outline = bool(text_outline)
        source = text_color or DEFAULT_RUSSIAN_COLOR
        target = text_color or DEFAULT_CHINESE_COLOR
        self._text_colors = (source, target, target)
        self._outline_color = outline_color
        self._requested_sizes = sizes
        if fit:
            self._layout()
        else:
            if 1 in changed:
                self._reflow()
                if self._row_count > 2:
                    changed.append(2)
            if restyle:
                changed = list(range(self._row_count))
            self._update_rows(changed)
        return True

    @property
    def rendered_ids(self) -> tuple[int, int]:
        return self._cue_ids

    @property
    def page_count(self) -> int:
        return len(self._pages)

    @property
    def has_next_page(self) -> bool:
        return self.page_index + 1 < self.page_count

    def fits_clause(self, text: str, source_words: int) -> bool:
        """Leave room for the continuation. Never turn a page for a prefix."""
        if (not source_words or self.has_next_page or not self.effective_chinese_font_size
                or getattr(self, "growing", False)):
            return False
        available = self._size[0] - 2 * self.PADDING
        if 2 * self._caption_width(text) > available:
            return False
        if self._options.layout == "single":
            # At a natural break the paginator may leave just this clause
            # on page one. Allow a quarter extra for length variation.
            units = _estimated_units(text, source_words)
            return units <= 100 and self._caption_width("字" * units) <= _SINGLE_LINE_RATIO * available
        return True

    @property
    def page_text(self) -> str:
        return "".join(self._visible[1:]) if self._pages else self._texts[1]

    @property
    def growing(self) -> bool:
        return bool(self._opening)

    def complete_page(self) -> None:
        """Reveal in the already measured lines, with no movement or turn."""
        self._opening = 0
        self._select_page()
        self._update_rows((1, 2) if self._row_count > 2 else (1,))

    @property
    def page_lines(self) -> tuple[str, ...]:
        return tuple(line for line in self._visible[1:3] if line)

    def _select_page(self) -> None:
        lines = self._pages[self.page_index].lines if self._pages else (self._texts[1],)
        self._visible[1] = lines[0]
        self._visible[2] = lines[1] if len(lines) > 1 else ""
        if self._opening:
            self._visible[1] = lines[0][:self._opening]
            self._visible[2] = self._visible[2][:max(0, self._opening - len(lines[0]))]

    def next_page(self) -> None:
        if self.has_next_page:
            self.page_index += 1
            self._anchor = self._pages[self.page_index].start
            self._select_page()
            self._update_rows((1, 2) if self._row_count > 2 else (1,))

    def _reflow(self) -> None:
        width = self._size[0] - self.PADDING * 2
        size = self.effective_chinese_font_size
        key = (width, size, self._options.layout, self._text_outline)
        if self._page_key == key:
            return
        self._page_key = key

        @lru_cache(maxsize=256)
        def measure(text: str) -> int:
            return self._caption_width(text)

        rows = 2 if self._options.layout == "double" else 1
        self._pages = paginate(self._texts[1], width, rows, measure)
        if len(self._pages) != 1:
            # Physical turns take precedence. Never stage a page inside a
            # sequence already limited by the available pixels.
            self._opening = 0
        elif self._opening_target:
            self._opening = opening_end(self._texts[1], self._opening_target)
        self._opening_target = 0.
        if rows == 2 and self._clause_end and self._pages:
            # If the final sentence outgrows the room to the right of the
            # painted clause, use the spare line at its natural break. Never
            # add a page or change any page boundary to make a prefix fit.
            page = self._pages[0]
            room = min(width, (width + measure("字" * self._reserved_units)) / 2)
            if self._clause_end < len(page.lines[0]) and measure(page.lines[0]) > room:
                head, tail = page.text[:self._clause_end], page.text[self._clause_end:]
                if measure(head) <= room and measure(tail) <= width:
                    self._pages = (Page(page.start, page.end, (head, tail)), *self._pages[1:])
        self.page_index = next((i for i, page in enumerate(self._pages) if page.end > self._anchor), 0)
        self._select_page()
