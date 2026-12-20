"""Bilingual overlay with independently measured and cached text rows."""

from __future__ import annotations

import sys
import time
from dataclasses import dataclass
from functools import lru_cache
from typing import Any, Callable

from ..caption_options import CaptionOptions
from .pagination import Page, paginate
from .state import DEFAULT_CHINESE_COLOR, DEFAULT_OUTLINE_COLOR, DEFAULT_RUSSIAN_COLOR
from .reading import CATCHUP_RATE, NORMAL_RATE, WAIT_LIMIT, reading_seconds, reading_units


def single_line_text(text: str) -> str:
    """Keep complete text while removing embedded line and paragraph breaks."""

    return " ".join(text.split())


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
        # Row 0 is the main source, 1 and 2 are Chinese and 3 is the
        # optional smaller preview above an aligned pair.
        self._visible = ["", "", "", ""]
        self._options = CaptionOptions().for_mode("reading")
        self._extra_preview = False
        self._pages: tuple[Page, ...] = ()
        self.page_index = 0
        self._anchor = 0
        self._page_key: tuple[object, ...] | None = None
        self._paused_at: float | None = None
        self._requested_sizes = (20, 34)
        self.effective_russian_font_size = 20
        self.effective_chinese_font_size = 34
        self._show_russian = True
        self._text_opacity = 1.0
        self._text_outline = False
        self._text_colors = (DEFAULT_RUSSIAN_COLOR, DEFAULT_CHINESE_COLOR,
                             DEFAULT_CHINESE_COLOR, DEFAULT_RUSSIAN_COLOR)
        self._outline_color = DEFAULT_OUTLINE_COLOR
        self._outline_groups: dict[int, list[tuple[int, int, int]]] = {}
        self._signature: tuple[object, ...] | None = None
        self._size = (0, 0)
        self._requested_height = 0
        self._rows: list[_Line | None] = [None] * 4
        self._tops = [0.] * 4
        self._bands: dict[int, tuple[int, int]] = {}
        self._destroyed = False
        self._timer: str | None = None
        self._started_at = [0.] * 4
        self._units = 0.
        self._normal = self._fast = 1.5
        self._waiting_since: float | None = None
        self._tail_since: float | None = None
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
        waiting: bool = False,
        text_opacity: float = 1.0,
        text_outline: bool = False,
        text_color: str | None = None,
        outline_color: str = DEFAULT_OUTLINE_COLOR,
        options: CaptionOptions | None = None,
        extra_preview: str = "",
        dim_source: bool = False,
        paused: bool = False,
    ) -> bool:
        options = options or CaptionOptions().for_mode("reading")
        extra = show_russian and options.aligned and options.separate_preview
        extra_preview = single_line_text(extra_preview) if extra else ""
        now = self._clock()
        if paused and self._paused_at is None:
            self._paused_at = now
            self._cancel_animation()
        elif not paused and self._paused_at is not None:
            shift = now - self._paused_at
            self._started_at = [start + shift for start in self._started_at]
            if self._waiting_since is not None:
                self._waiting_since += shift
            if self._tail_since is not None:
                self._tail_since += shift
            self._paused_at = None
        if self._paused_at is not None:
            now = self._paused_at
        texts = (single_line_text(russian) if show_russian else "", single_line_text(chinese))
        cue_ids = (cue_ids[0] if show_russian else 0, cue_ids[1])
        signature = (
            cue_ids, texts, show_russian,
            int(russian_font_size), int(chinese_font_size),
            float(text_opacity), bool(text_outline), text_color, outline_color,
            options, extra_preview, dim_source, paused,
        )
        if self._options.paginated and not options.paginated:
            self._started_at[1] = now
            self._tail_since = self._waiting_since = None
        if (texts[1], cue_ids[1]) != (self._texts[1], self._cue_ids[1]):
            self._tail_since = self._waiting_since = None
            self._anchor = 0
            self._page_key = None
        if waiting and self._waiting_since is None and options.adaptive:
            self._waiting_since = now
        if not options.adaptive:
            self._waiting_since = None
        if signature == self._signature:
            return False
        sizes = (int(russian_font_size), int(chinese_font_size))
        fit = (self._signature is None or show_russian != self._show_russian
               or sizes != self._requested_sizes or text_outline != self._text_outline
               or options.layout != self._options.layout or extra != self._extra_preview
               or options.paginated != self._options.paginated)
        restyle = self._signature is None or signature[2:10] != self._signature[2:10]
        self._signature = signature
        changed = [i for i in range(2) if (texts[i], cue_ids[i]) != (self._texts[i], self._cue_ids[i])]
        if texts[1] != self._texts[1]:
            self._units = reading_units(texts[1])
        if extra_preview != self._visible[3]:
            if not self._visible[3] or not extra_preview.startswith(self._visible[3] + " "):
                self._started_at[3] = now
            changed.append(3)
        for index, (old, new) in enumerate(zip(self._texts, texts)):
            grows = index == 0 and old and new.startswith(old + " ")
            if cue_ids[index] != self._cue_ids[index] or (old != new and not grows):
                self._started_at[index] = now
        self._texts = texts
        self._visible[0], self._visible[3] = texts[0], extra_preview
        self._options, self._extra_preview = options, extra
        self._cue_ids = cue_ids
        self._show_russian = show_russian
        self._text_opacity = min(1.0, max(0.0, float(text_opacity)))
        self._text_outline = bool(text_outline)
        source = text_color or DEFAULT_RUSSIAN_COLOR
        target = text_color or DEFAULT_CHINESE_COLOR
        muted = "#" + "".join(f"{round(int(source[i:i+2], 16) * .78):02x}" for i in (1, 3, 5))
        if self._text_colors[0] != (muted if dim_source else source) and 0 not in changed:
            changed.append(0)
        self._text_colors = (muted if dim_source else source, target, target, muted)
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
            if changed:
                self._update_rows(changed)
            else:
                self._frame(tuple(range(len(self._items))), content=True)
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
        return ru, zh, zh, max(8, round(ru * .76))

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

    @property
    def page_text(self) -> str:
        return self._pages[self.page_index].text if self._pages else self._texts[1]

    @property
    def page_lines(self) -> tuple[str, ...]:
        return tuple(line for line in self._visible[1:3] if line)

    def _select_page(self) -> None:
        lines = self._pages[self.page_index].lines if self._pages else (self._texts[1],)
        self._visible[1] = lines[0]
        self._visible[2] = lines[1] if len(lines) > 1 else ""

    def next_page(self) -> None:
        if self.has_next_page and self._paused_at is None:
            self.page_index += 1
            self._anchor = self._pages[self.page_index].start
            self._select_page()
            self._update_rows((1, 2) if len(self._items) > 2 else (1,))

    def _reflow(self) -> None:
        width = self._size[0] - self.PADDING * 2
        size = self.effective_chinese_font_size
        key = (width, size, self._options.layout, self._options.paginated, self._text_outline)
        if self._page_key == key:
            return
        self._page_key = key

        @lru_cache(maxsize=256)
        def measure(text: str) -> int:
            left, _, right, _ = self._bounds(1, text, size)
            return right - left

        rows = 2 if self._options.layout == "double" else 1
        self._pages = paginate(self._texts[1], width, rows, measure) if self._options.paginated else ()
        self.page_index = next((i for i, page in enumerate(self._pages) if page.end > self._anchor), 0)
        self._select_page()

    def _layout(self) -> None:
        """Fit the enabled language slots only when the viewport or style changes."""
        if self._destroyed:
            return
        order = ([3] if self._extra_preview else []) + ([0] if self._show_russian else []) + [1]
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
            if i in (1, 2) and self._options.paginated:
                overflow = 0
            x = self.PADDING if overflow else (width - text_width) / 2
            y = self._tops[i] - top
            if i == 1 and 2 in self._bands and not self._visible[2]:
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
    def scroll_screens(self) -> float:
        row = self._rows[1]
        return row.overflow / max(1, self._size[0] - self.PADDING * 2) if row else 0.

    def chinese_finished(self) -> bool:
        """A delayed animation frame must not cost the reader the last characters."""
        row = self._rows[1]
        if not row or not row.overflow or not self._text_opacity:
            return True
        now = self._paused_at if self._paused_at is not None else self._clock()
        return self._tail_since is not None and now - self._tail_since >= 0.45

    def _motion(self, i: int, row: _Line, now: float) -> tuple[float, bool]:
        if not row.overflow or not self._text_opacity:
            return 0.0, False
        elapsed = max(0.0, now - self._started_at[i])
        travel = row.overflow / self.SPEED
        pause = self.PAUSE
        if i == 1:
            pause = min(pause, self._fast / 4)
            travel = min(travel, self._normal - pause - 0.55)
            phase = elapsed
            if self._waiting_since is not None:
                # Change only the remaining journey. Never jump to a new offset.
                queued = self._waiting_since - self._started_at[i]
                if queued <= 0:
                    travel = min(travel, self._fast - pause - 0.55)
                else:
                    switch = max(pause, queued)
                    remaining = pause + travel - switch
                    budget = queued + WAIT_LIMIT - 0.55 - switch
                    if remaining > budget and elapsed > switch:
                        fastest = remaining / travel * (self._fast - pause - 0.55)
                        phase = switch + (elapsed - switch) * remaining / max(fastest, budget)
        else:
            phase = elapsed % (travel + pause * 2)
        offset = min(row.overflow, max(0.0, phase - pause) * row.overflow / travel)
        return offset, i in (0, 3) or phase < pause + travel

    def _frame(self, changed: tuple[int, ...] | list[int], *, content: bool) -> None:
        now = self._paused_at if self._paused_at is not None else self._clock()
        if content:
            hold = self._options.min_hold
            self._normal = reading_seconds(self._units, NORMAL_RATE, hold, scroll_screens=self.scroll_screens)
            self._fast = reading_seconds(self._units, CATCHUP_RATE, hold, scroll_screens=self.scroll_screens)
        animate = False
        for i, row in enumerate(self._rows):
            if row is None:
                continue
            offset, moving = self._motion(i, row, now)
            animate |= moving or (i not in changed and row.offset != offset)
            if i not in changed:
                continue
            if self._layer is None and (content or row.offset != offset):
                self.canvas.coords(row.item, row.origin_x - offset, row.origin_y)
                for item, dx, dy in self._outline_groups.get(row.item, ()):
                    self.canvas.coords(item, row.origin_x - offset + dx, row.origin_y + dy)
            row.offset = offset
            if i == 1:
                if moving:
                    self._tail_since = None
                elif self._tail_since is None:
                    self._tail_since = now
        if self._layer is not None:
            offsets = tuple(round(row.offset) for row in self._lines)
            if content:
                self._present(offsets)
            else:
                self._layer.move_offsets(offsets)
        if animate and self._timer is None and self._paused_at is None:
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
            self._frame(tuple(range(len(self._items))), content=False)
