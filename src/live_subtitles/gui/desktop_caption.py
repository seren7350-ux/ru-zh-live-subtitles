"""One non-activating caption surface. No controls, menus or child HWNDs."""
from __future__ import annotations

import math
import time

from .caption_flow import CaptionFlow
from .desktop_geometry import Area, Screen
from .direct2d import Font, Graphics, Rect, Surface
from .state import SubtitleViewState

_WAITING = {"zh": "等待语音输入…", "ru": "Ожидание речи…", "en": "Waiting for speech…"}


class DesktopCaption(CaptionFlow):
    def __init__(self, graphics: Graphics, screen: Screen, state: SubtitleViewState,
                 saved: Area | None, *, clock=time.monotonic) -> None:
        super().__init__(clock)
        self.screen, self.state = screen, state
        self.area = screen.caption(state, saved)
        self.auto_height = not saved or not saved[3]
        self.hidden = False
        self._size = self.area[2:]
        self.surface = Surface(graphics, *self._size, layered=True)
        self._widths: dict[str, int] = {}
        self._needs_paint = True
        self._background: tuple[float, str] | None = None
        self._shift = 0
        self._source_width = 0.
        self.render()

    def close(self) -> None:
        self.surface.close()

    def recreate(self) -> None:
        previous = self.surface
        self.surface = Surface(previous.g, *self._size, layered=True)
        previous.close()
        self._needs_paint = True

    @property
    def preference(self) -> Area:
        x, y, w, h = self.area
        return x, y, w, 0 if self.auto_height else h

    @property
    def visible(self) -> bool:
        return not self.hidden and (self.state.opacity > 0 or self.state.text_opacity > 0)

    @property
    def waiting(self) -> str:
        if self.state.opacity == 0 and not any(self._visible):
            return _WAITING.get(self.state.ui_language, _WAITING["en"])
        return ""

    def reset(self, screen: Screen) -> None:
        self.hidden = False
        self.place(screen, screen.caption(self.state), True)

    def place(self, screen: Screen, area: Area, auto_height: bool) -> None:
        resized = self._size != area[2:]
        if resized:
            previous = self.surface
            self.surface = Surface(previous.g, *area[2:], layered=True)
            previous.close()
        reflow = resized or screen.dpi != self.screen.dpi
        self.auto_height, self.screen, self.area, self._size = auto_height, screen, area, area[2:]
        if reflow:
            self._page_key = None
            self._layout()

    def render(self) -> None:
        s = self.state
        self.render_lines(s.russian_line, s.chinese_line, cue_ids=s.visible_ids,
                          show_russian=s.show_russian, options=s.captions,
                          leading_words=len(s.reading.leading.russian_text.split()) if s.reading.leading else 0,
                          target_units=s.reading.target_units, russian_font_size=s.russian_font_size,
                          chinese_font_size=s.chinese_font_size, text_opacity=s.text_opacity,
                          text_outline=s.text_outline, text_color=s.text_color,
                          outline_color=s.effective_outline_color)
        if self._background != (s.opacity, s.ui_language):
            self._background = (s.opacity, s.ui_language)
            self._needs_paint = True

    def _layout(self) -> None:
        pixel = self.screen.px
        self.PADDING = pixel(9)
        self.gap = pixel(3)
        rows = 2 if self._options.layout == "double" else 1
        ru, zh = self._requested_sizes
        while True:
            self.zh = Font(round(zh * self.screen.dpi / 72), 600, True)
            self.ru = Font(round(ru * self.screen.dpi / 72), 500)
            self.zh_height = self.surface.line_height(self.zh)
            self.ru_height = self.surface.line_height(self.ru) + self.gap if self._show_russian else 0
            need = self.ru_height + rows * self.zh_height + (rows - 1) * self.gap
            if need + pixel(8) <= self._size[1] or (zh <= 12 and ru <= 8):
                break
            ru, zh = max(8, ru - 1), max(12, zh - 1)
        self.top = (self._size[1] - need) / 2
        self.effective_russian_font_size, self.effective_chinese_font_size = ru, zh
        budget = 2 * max(2, math.ceil(self.zh.edge)) if self._text_outline else 4
        if getattr(self, "_measure_key", None) != (self.zh, budget):
            self._widths.clear()
            self._measure_key = self.zh, budget
            self._page_key = None
        self._reflow()
        self._update_rows((0, 1, 2))

    def _caption_width(self, text: str) -> int:
        if text not in self._widths:
            if len(self._widths) >= 512:
                self._widths.clear()
            self._widths[text] = math.ceil(self.surface.measure(text, self.zh)) + self._measure_key[1]
        return self._widths[text]

    def _update_rows(self, changed: tuple[int, ...] | list[int]) -> None:
        if 0 in changed:
            self._source_width = self.surface.measure(self._visible[0], self.ru)
        self._needs_paint = True

    @property
    def chinese_overflow(self) -> bool:
        return any(self._caption_width(line) > self._size[0] - 2 * self.PADDING for line in self.page_lines)

    def paint(self, *, force: bool = False) -> bool:
        if not self.visible:
            return False
        extra = self._source_width - self._size[0] + 2 * self.PADDING
        shift = 0
        if extra > 0 and self._text_opacity:
            speed = self.SPEED * self.screen.dpi / 96
            elapsed = (self._clock() - self._source_started) % (extra / speed + 2 * self.PAUSE)
            shift = round(min(extra, max(0., (elapsed - self.PAUSE) * speed)))
        if not (force or self._needs_paint or shift != self._shift):
            return False
        self._shift = shift
        # A one-unit alpha hit surface keeps the entire transparent HWND draggable.
        with self.surface.frame(0, 1 / 255) as target:
            target.box(Rect(0, 0, *self._size), 0x10131a, self.screen.px(10), alpha=self.state.opacity)
            if self._text_opacity:
                self._draw_text(target)
        self._needs_paint = False
        return True

    def _draw_text(self, s: Surface) -> None:
        w, h = self._size
        pad = self.PADDING
        stroke = int(self._outline_color[1:], 16) if self._text_outline else None
        fg, source = int(self._text_colors[1][1:], 16), int(self._text_colors[0][1:], 16)
        if waiting := self.waiting:
            font = self.zh
            width = s.measure(waiting, font)
            if width > w - 2 * pad:
                font = font._replace(size=max(1, int(font.size * (w - 2 * pad) / width)))
            s.caption((w - s.measure(waiting, font)) / 2, h / 2, waiting, font, fg, self._text_opacity, stroke)
            return
        if self._visible[0]:
            x = max(pad, (w - self._source_width) / 2) - self._shift
            margin = max(0, pad - math.ceil(self.ru.edge) - 2)
            with s.clip(Rect(margin, 0, w - 2 * margin, h)):
                s.caption(x, self.top + (self.ru_height - self.gap) / 2,
                          self._visible[0], self.ru, source, self._text_opacity, stroke)
        if not self._pages:
            return
        lines = self._pages[self.page_index].lines
        anchored = bool(self._reserved_units and self.page_index == 0)
        y = self.top + self.ru_height + self.zh_height / 2
        if self._options.layout == "double" and len(lines) == 1 and not anchored:
            y += (self.zh_height + self.gap) / 2
        for index, text in enumerate(lines):
            x = pad if index == 0 and anchored else max(pad, (w - s.measure(text, self.zh)) / 2)
            s.caption(x, y, self._visible[index + 1], self.zh, fg, self._text_opacity, stroke)
            y += self.zh_height + self.gap
