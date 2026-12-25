"""Bilingual overlay with independently measured and cached text rows."""

from __future__ import annotations

import sys
import time
from dataclasses import dataclass
from functools import lru_cache
from typing import Any, Callable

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


@dataclass
class _Line:
    item: int
    origin_x: float
    origin_y: float
    overflow: float
    offset: float = 0.0


class SingleLineSubtitleView:
    """Each Tk/GDI+ row is one physical line. A logical cue can span pages."""

    PADDING = 6
    GAP = 4
    SPEED = 42.0
    PAUSE = 1.2
    FRAME_MS = 33

    def __init__(
        self,
        parent: Any,
        *,
        tk_module: Any,
        on_width_changed: Callable[[int], None] | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.tk = tk_module
        self._clock = clock
        self._on_width_changed = on_width_changed
        self.container = tk_module.Frame(parent, background="#111318")
        self.canvas = tk_module.Canvas(
            self.container, background="#111318", highlightthickness=0,
            borderwidth=0, width=1, height=1,
        )
        self.canvas.pack(fill="both", expand=True)
        self._layer = None
        self._hit_layer = None
        if sys.platform == "win32" and hasattr(tk_module, "Toplevel"):
            from .caption_layer import CaptionLayer

            root = self.canvas.winfo_toplevel()
            self._layer = CaptionLayer(root, self.canvas, tk_module=tk_module)
            self._hit_layer = CaptionLayer(root, self.canvas, tk_module=tk_module, hit_only=True)
            self._layer.hit_surface = self._hit_layer
        self._items = [
            self.canvas.create_text(0, 0, anchor="nw", fill="#d8dbe2", width=0),
            self.canvas.create_text(0, 0, anchor="nw", fill="#ffffff", width=0),
        ]
        self._texts = ("", "")
        self._cue_ids = (0, 0)
        self._ruler: int | None = None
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
        self._outline_groups: dict[int, list[tuple[int, int, int]]] = {}
        self._signature: tuple[object, ...] | None = None
        self._size = (0, 0)
        self._requested_height = 0
        self._rows: list[_Line | None] = [None] * 3
        self._tops = [0.] * 3
        self._bands: dict[int, tuple[int, int]] = {}
        self._destroyed = False
        self._timer: str | None = None
        self._source_started = 0.
        self.canvas.bind("<Configure>", self._on_configure)
        self.canvas.bind("<Destroy>", self._on_destroy)
        if self._layer is not None:
            from .windows_taskbar import bind_window_lifecycle

            # Native restoration maps descendants after the root's lifecycle
            # callbacks; an unchanged canvas size would otherwise miss it.
            bind_window_lifecycle(self.canvas, "<Map>", lambda _event: self.sync_window(resume=False))

    def _on_destroy(self, event: Any) -> None:
        if event.widget is self.canvas:
            self._destroyed = True
            self._cancel_animation()
            if self._layer is not None:
                self._layer.close()
            if self._hit_layer is not None:
                self._hit_layer.close()

    def _cancel_animation(self) -> None:
        if self._timer is not None:
            try:
                self.canvas.after_cancel(self._timer)
            except self.tk.TclError:
                pass
            self._timer = None

    def set_pointer_handlers(self, handlers: dict[str, Callable[..., Any]]) -> None:
        if self._layer is not None:
            self._layer.set_pointer_handlers(handlers)
        if self._hit_layer is not None:
            self._hit_layer.set_pointer_handlers(handlers)

    def set_background_opacity(self, opacity: float) -> None:
        if self._hit_layer is not None:
            self._hit_layer.set_hit_enabled(opacity == 0)

    def set_cursor(self, cursor: str) -> None:
        for layer in (self._layer, self._hit_layer):
            if layer is not None:
                layer.set_cursor(cursor)

    def sync_window(self, *, resume: bool = True) -> None:
        if self._layer is not None and not self._destroyed:
            assert self._hit_layer is not None
            self._hit_layer.sync_window(resume=resume)
            self._layer.sync_window(resume=resume)

    def prepare_window_change(self) -> None:
        if self._layer is not None and not self._destroyed:
            self._layer.prepare_window_change()
        if self._hit_layer is not None and not self._destroyed:
            self._hit_layer.prepare_window_change()

    def _on_configure(self, event: Any) -> bool:
        size = (max(1, int(event.width)), max(1, int(event.height)))
        if size == self._size:
            return False
        self._size = size
        if self._hit_layer is not None:
            self._hit_layer.sync_window()
        if self._on_width_changed is not None:
            self._on_width_changed(max(1, size[0] - self.PADDING * 2))
        self._layout()
        return True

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
                if len(self._items) > 2:
                    changed.append(2)
            if restyle:
                changed = list(range(len(self._items)))
            self._update_rows(changed)
        return True

    @property
    def _lines(self) -> list[_Line]:
        return [row for row in self._rows if row is not None]

    def _font(self, index: int, size: int) -> tuple[Any, ...]:
        return ("Microsoft YaHei UI", size, "bold") if index in (1, 2) else ("Segoe UI", size)

    def _bounds(self, index: int, text: str, size: int) -> tuple[int, int, int, int]:
        item = self._items[index]
        self.canvas.itemconfigure(item, text=text, font=self._font(index, size),
                                  fill=self._text_colors[index], state="normal")
        self.canvas.coords(item, 0, 0)
        left, top, right, bottom = self.canvas.bbox(item)
        edge = int(self._text_outline)
        return left - edge, top - edge, right + edge, bottom + edge

    @staticmethod
    def _sizes(ru: int, zh: int) -> tuple[int, ...]:
        return ru, zh, zh

    def _heights(self, sizes: tuple[int, int], order: list[int]) -> dict[int, int]:
        points = self._sizes(*sizes)
        heights: dict[int, int] = {}
        for i in order:
            if i == 2:
                heights[i] = heights[1]
                continue
            _, top, _, bottom = self._bounds(i, "中" if i == 1 else "Я", points[i])
            heights[i] = bottom - top
        return heights

    @property
    def rendered_ids(self) -> tuple[int, int]:
        return self._cue_ids

    @property
    def page_count(self) -> int:
        return len(self._pages)

    @property
    def has_next_page(self) -> bool:
        return self.page_index + 1 < self.page_count

    def _caption_width(self, text: str) -> int:
        # _bounds uses a real display item. Measuring a rejected candidate
        # on that item would overwrite or unhide the current page.
        if self._ruler is None:
            self._ruler = self.canvas.create_text(0, 0, anchor="nw", width=0, state="hidden")
        font = self._font(1, self.effective_chinese_font_size)
        self.canvas.itemconfigure(self._ruler, text=text, font=font, state="normal")
        try:
            left, _, right, _ = self.canvas.bbox(self._ruler)
            return right - left + 2 * int(self._text_outline)
        finally:
            self.canvas.itemconfigure(self._ruler, text="", state="hidden")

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
        self._update_rows((1, 2) if len(self._items) > 2 else (1,))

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
            self._update_rows((1, 2) if len(self._items) > 2 else (1,))

    def _reflow(self) -> None:
        width = self._size[0] - self.PADDING * 2
        size = self.effective_chinese_font_size
        key = (width, size, self._options.layout, self._text_outline)
        if self._page_key == key:
            return
        self._page_key = key

        @lru_cache(maxsize=256)
        def measure(text: str) -> int:
            left, _, right, _ = self._bounds(1, text, size)
            return right - left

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

    def _layout(self) -> None:
        """Fit the enabled language slots only when the viewport or style changes."""
        if self._destroyed:
            return
        order = ([0] if self._show_russian else []) + [1]
        if self._options.layout == "double":
            order.append(2)
        while len(self._items) <= max(order):
            self._items.append(self.canvas.create_text(0, 0, anchor="nw", width=0))
        sizes = self._requested_sizes
        heights = self._heights(sizes, order)
        padding = 2 * self.PADDING + self.GAP * (len(order) - 1)
        required = sum(heights.values()) + padding
        if required != self._requested_height:
            self._requested_height = required
            self.canvas.configure(height=required)
        minimum = (min(8, sizes[0]), min(12, sizes[1]))
        height = self._size[1]
        while sum(heights.values()) + padding > height and sizes != minimum:
            sizes = max(minimum[0], sizes[0] - 1), max(minimum[1], sizes[1] - 1)
            heights = self._heights(sizes, order)
        self.effective_russian_font_size, self.effective_chinese_font_size = sizes
        top = (height - sum(heights.values()) - padding) / 2 + self.PADDING
        self._bands = {}
        for i in order:
            self._tops[i] = top
            bottom = top + heights[i]
            self._bands[i] = (0 if order[0] == i else round(top - self.GAP / 2),
                              height if order[-1] == i else round(bottom + self.GAP / 2))
            top = bottom + self.GAP
        self._reflow()
        self._update_rows(tuple(range(len(self._items))))

    def _update_rows(self, changed: tuple[int, ...] | list[int]) -> None:
        width = self._size[0]
        sizes = self._sizes(self.effective_russian_font_size, self.effective_chinese_font_size)
        for i in changed:
            item = self._items[i]
            for outline, _, _ in self._outline_groups.pop(item, []):
                self.canvas.delete(outline)
            self._rows[i] = None
            if not self._visible[i] or i not in self._bands or width <= self.PADDING * 2:
                self.canvas.itemconfigure(item, text="", state="hidden")
                continue
            left, top, right, _ = self._bounds(i, self._visible[i], sizes[i])
            text_width = right - left
            overflow = max(0, text_width - (width - 2 * self.PADDING))
            x = self.PADDING if overflow else (width - text_width) / 2
            reserve_second = False
            if i and self._opening:
                # Center the completed row from the first paint. A hidden
                # second row reserves its band as well.
                lines = self._pages[0].lines
                x = (width - self._caption_width(lines[i-1])) / 2
                reserve_second = len(lines) == 2
            if i == 1 and self._reserved_units and self.page_index == 0:
                # The worker has not supplied the suffix at the first paint.
                # Even two rows can fill beyond an estimate. Reserve the
                # entire first row and keep its origin through confirmation.
                x = self.PADDING
                reserve_second = True
            y = self._tops[i] - top
            if i == 1 and 2 in self._bands and not (reserve_second or self._visible[2]):
                # Center a one-line page without resizing the window or
                # shifting the Russian row whenever the caption changes.
                y += (self._tops[2] - self._tops[1]) / 2
            row = _Line(item, x - left, y, overflow)
            self._rows[i] = row
            if self._layer is not None or self._text_opacity == 0:
                # Tk supplies glyph metrics. Only the native alpha surface paints the text.
                self.canvas.itemconfigure(item, state="hidden")
            elif self._text_outline:
                group = self._outline_groups[item] = []
                for dx in (-1, 0, 1):
                    for dy in (-1, 0, 1):
                        if dx or dy:
                            outline = self.canvas.create_text(0, 0, anchor="nw", width=0,
                                text=self._visible[i], font=self._font(i, sizes[i]), fill=self._outline_color)
                            self.canvas.tag_lower(outline)
                            group.append((outline, dx, dy))
        self._frame(changed, content=True)

    @property
    def chinese_overflow(self) -> bool:
        return any(row is not None and row.overflow > 0 for row in self._rows[1:])

    def _frame(self, changed: tuple[int, ...] | list[int], *, content: bool) -> None:
        # Chinese pages stay still. Only an optional, over-wide source row moves.
        source = self._rows[0]
        animate = bool(source and source.overflow and self._text_opacity)
        for i, row in enumerate(self._rows):
            if row is None:
                continue
            if i not in changed:
                continue
            offset = 0.
            if i == 0 and animate:
                elapsed = max(0., self._clock() - self._source_started)
                phase = elapsed % (row.overflow / self.SPEED + 2 * self.PAUSE)
                offset = min(row.overflow, max(0., phase - self.PAUSE) * self.SPEED)
            if self._layer is None and (content or row.offset != offset):
                self.canvas.coords(row.item, row.origin_x - offset, row.origin_y)
                for item, dx, dy in self._outline_groups.get(row.item, ()):
                    self.canvas.coords(item, row.origin_x - offset + dx, row.origin_y + dy)
            row.offset = offset
        if self._layer is not None:
            offsets = tuple(round(row.offset) for row in self._lines)
            if content:
                self._present(offsets)
            else:
                self._layer.move_offsets(offsets)
        if animate and self._timer is None:
            self._timer = self.canvas.after(self.FRAME_MS, self._tick)
        elif not animate:
            self._cancel_animation()

    def _present(self, offsets: tuple[int, ...]) -> None:
        assert self._layer is not None
        sizes = self._sizes(self.effective_russian_font_size, self.effective_chinese_font_size)
        specs = []
        for i, row in enumerate(self._rows):
            if row is not None:
                band = self._bands[i]
                if i == 1 and 2 in self._bands and not self._visible[2]:
                    band = band[0], self._bands[2][1]
                specs.append(dict(x=row.origin_x, y=row.origin_y, anchor="nw", width=0,
                                  text=self._visible[i], font=self._font(i, sizes[i]),
                                  fill=self._text_colors[i],
                                  outline=self._outline_color if self._text_outline else None,
                                  row=i, overflow=row.overflow,
                                  band=band))
        self._layer.render(specs, offsets=offsets, opacity=self._text_opacity, size=self._size)

    def _tick(self) -> None:
        self._timer = None
        if not self._destroyed:
            self._frame((0,), content=False)
