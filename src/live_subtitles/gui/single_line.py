"""One subtitle per language, fitted vertically and animated only on overflow."""

from __future__ import annotations

import sys
import time
from dataclasses import dataclass
from typing import Any, Callable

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
    """Canvas text never wraps; each language moves only when it overflows."""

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
        self._items = (
            self.canvas.create_text(0, 0, anchor="nw", fill="#d8dbe2", width=0),
            self.canvas.create_text(0, 0, anchor="nw", fill="#ffffff", width=0),
        )
        self._texts = ("", "")
        self._cue_ids = (0, 0)
        self._requested_sizes = (20, 34)
        self.effective_russian_font_size = 20
        self.effective_chinese_font_size = 34
        self._show_russian = True
        self._text_opacity = 1.0
        self._text_outline = False
        self._text_colors = (DEFAULT_RUSSIAN_COLOR, DEFAULT_CHINESE_COLOR)
        self._outline_color = DEFAULT_OUTLINE_COLOR
        self._outline_groups: dict[int, list[tuple[int, int, int]]] = {}
        self._signature: tuple[object, ...] | None = None
        self._size = (0, 0)
        self._requested_height = 0
        self._rows: list[_Line | None] = [None, None]
        self._tops = [0.0, 0.0]
        self._destroyed = False
        self._timer: str | None = None
        self._started_at = [0.0, 0.0]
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
    ) -> bool:
        texts = (single_line_text(russian) if show_russian else "", single_line_text(chinese))
        cue_ids = (cue_ids[0] if show_russian else 0, cue_ids[1])
        signature = (
            cue_ids, texts, show_russian,
            int(russian_font_size), int(chinese_font_size),
            float(text_opacity), bool(text_outline), text_color, outline_color,
        )
        if (texts[1], cue_ids[1]) != (self._texts[1], self._cue_ids[1]):
            self._tail_since = self._waiting_since = None
        if waiting and self._waiting_since is None:
            self._waiting_since = self._clock()
        if signature == self._signature:
            return False
        sizes = (int(russian_font_size), int(chinese_font_size))
        fit = (self._signature is None or show_russian != self._show_russian
               or sizes != self._requested_sizes or text_outline != self._text_outline)
        restyle = self._signature is None or signature[2:] != self._signature[2:]
        self._signature = signature
        changed = [i for i in range(2) if (texts[i], cue_ids[i]) != (self._texts[i], self._cue_ids[i])]
        if texts[1] != self._texts[1]:
            units = reading_units(texts[1])
            self._normal = reading_seconds(units, NORMAL_RATE)
            self._fast = reading_seconds(units, CATCHUP_RATE)
        for index, (old, new) in enumerate(zip(self._texts, texts)):
            grows = index == 0 and old and new.startswith(old + " ")
            if cue_ids[index] != self._cue_ids[index] or (old != new and not grows):
                self._started_at[index] = self._clock()
        self._texts = texts
        self._cue_ids = cue_ids
        self._show_russian = show_russian
        self._text_opacity = min(1.0, max(0.0, float(text_opacity)))
        self._text_outline = bool(text_outline)
        self._text_colors = (text_color or DEFAULT_RUSSIAN_COLOR, text_color or DEFAULT_CHINESE_COLOR)
        self._outline_color = outline_color
        self._requested_sizes = sizes
        if fit:
            self._layout()
        elif restyle and (self._layer is None or changed):
            self._update_rows((0, 1))
        elif changed:
            self._update_rows(changed)
        else:
            self._frame((0, 1), content=True)
        return True

    @property
    def _lines(self) -> list[_Line]:
        return [row for row in self._rows if row is not None]

    def _font(self, index: int, size: int) -> tuple[Any, ...]:
        return ("Microsoft YaHei UI", size, "bold") if index else ("Segoe UI", size)

    def _bounds(self, index: int, text: str, size: int) -> tuple[int, int, int, int]:
        item = self._items[index]
        self.canvas.itemconfigure(item, text=text, font=self._font(index, size),
                                  fill=self._text_colors[index], state="normal")
        self.canvas.coords(item, 0, 0)
        left, top, right, bottom = self.canvas.bbox(item)
        edge = int(self._text_outline)
        return left - edge, top - edge, right + edge, bottom + edge

    def _heights(self, sizes: tuple[int, int]) -> list[int]:
        heights = []
        for i, letter in enumerate(("Я", "中")):
            if i == 0 and not self._show_russian:
                heights.append(0)
            else:
                _, top, _, bottom = self._bounds(i, letter, sizes[i])
                heights.append(bottom - top)
        return heights

    def _layout(self) -> None:
        """Fit the enabled language slots only when the viewport or style changes."""
        if self._destroyed:
            return
        sizes = self._requested_sizes
        heights = self._heights(sizes)
        padding = 2 * self.PADDING + self.GAP * self._show_russian
        required = sum(heights) + padding
        if required != self._requested_height:
            self._requested_height = required
            self.canvas.configure(height=required)
        minimum = (min(8, sizes[0]), min(12, sizes[1]))
        height = self._size[1]
        while sum(heights) + padding > height and sizes != minimum:
            sizes = max(minimum[0], sizes[0] - 1), max(minimum[1], sizes[1] - 1)
            heights = self._heights(sizes)
        self.effective_russian_font_size, self.effective_chinese_font_size = sizes
        top = (height - sum(heights) - padding) / 2 + self.PADDING
        self._tops = [top, top + heights[0] + self.GAP * self._show_russian]
        self._update_rows((0, 1))

    def _update_rows(self, changed: tuple[int, ...] | list[int]) -> None:
        width = self._size[0]
        sizes = (self.effective_russian_font_size, self.effective_chinese_font_size)
        for i in changed:
            item = self._items[i]
            for outline, _, _ in self._outline_groups.pop(item, []):
                self.canvas.delete(outline)
            self._rows[i] = None
            if not self._texts[i] or width <= self.PADDING * 2:
                self.canvas.itemconfigure(item, text="", state="hidden")
                continue
            left, top, right, _ = self._bounds(i, self._texts[i], sizes[i])
            text_width = right - left
            overflow = max(0, text_width - (width - 2 * self.PADDING))
            x = self.PADDING if overflow else (width - text_width) / 2
            row = _Line(item, x - left, self._tops[i] - top, overflow)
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
                                text=self._texts[i], font=self._font(i, sizes[i]), fill=self._outline_color)
                            self.canvas.tag_lower(outline)
                            group.append((outline, dx, dy))
        self._frame(changed, content=True)

    def chinese_finished(self) -> bool:
        """A delayed animation frame must not cost the reader the last characters."""
        row = self._rows[1]
        if not row or not row.overflow or not self._text_opacity:
            return True
        return self._tail_since is not None and self._clock() - self._tail_since >= 0.45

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
        return offset, i == 0 or phase < pause + travel

    def _frame(self, changed: tuple[int, ...] | list[int], *, content: bool) -> None:
        now = self._clock()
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
        if animate and self._timer is None:
            self._timer = self.canvas.after(self.FRAME_MS, self._tick)
        elif not animate:
            self._cancel_animation()

    def _present(self, offsets: tuple[int, ...]) -> None:
        assert self._layer is not None
        sizes = (self.effective_russian_font_size, self.effective_chinese_font_size)
        divider = round(self._tops[1] - self.GAP / 2) if self._show_russian else 0
        bands = ((0, divider), (divider, self._size[1]))
        specs = []
        for i, row in enumerate(self._rows):
            if row is not None:
                specs.append(dict(x=row.origin_x, y=row.origin_y, anchor="nw", width=0,
                                  text=self._texts[i], font=self._font(i, sizes[i]),
                                  fill=self._text_colors[i],
                                  outline=self._outline_color if self._text_outline else None,
                                  row=i, overflow=row.overflow,
                                  band=bands[i]))
        self._layer.render(specs, offsets=offsets, opacity=self._text_opacity, size=self._size)

    def _tick(self) -> None:
        self._timer = None
        if not self._destroyed:
            self._frame((0, 1), content=False)
