"""Physical-pixel placement and non-client sizing of the two desktop windows."""
from __future__ import annotations

import ctypes as ct
from ctypes import wintypes as wt
from dataclasses import dataclass
from functools import lru_cache

from .state import SubtitleViewState
from .win32 import bind
from .workarea import MonitorInfo, fit_rectangle

Area = tuple[int, int, int, int]
Point = tuple[int, int]

# Standard Win32 WM_NCHITTEST results, also used by accessibility tools.
MOVE = 2
LEFT, RIGHT, TOP, TOP_LEFT, TOP_RIGHT, BOTTOM, BOTTOM_LEFT, BOTTOM_RIGHT = range(10, 18)
CURSORS = {MOVE: 32646, LEFT: 32644, RIGHT: 32644, TOP: 32645, BOTTOM: 32645,
           TOP_LEFT: 32642, BOTTOM_RIGHT: 32642, TOP_RIGHT: 32643, BOTTOM_LEFT: 32643}


@lru_cache(maxsize=1)
def _api():
    user = ct.WinDLL("user32", use_last_error=True)
    find = bind(user, "MonitorFromRect", wt.HANDLE, ct.POINTER(wt.RECT), wt.DWORD)
    info = bind(user, "GetMonitorInfoW", wt.BOOL, wt.HANDLE, ct.POINTER(MonitorInfo))
    dpi = bind(ct.WinDLL("shcore"), "GetDpiForMonitor", ct.c_long, wt.HANDLE, ct.c_int,
               ct.POINTER(wt.UINT), ct.POINTER(wt.UINT))
    return find, info, dpi


@dataclass(frozen=True)
class Screen:
    work: Area
    dpi: int = 96

    @classmethod
    def at(cls, rect: Area | None) -> Screen:
        x, y, w, h = rect or (0, 0, 1, 1)
        find, info, dpi = _api()
        handle = find(ct.byref(wt.RECT(x, y, x + w, y + max(h, 1))), 2)
        data = MonitorInfo()
        data.size = ct.sizeof(data)
        if not handle or not info(handle, ct.byref(data)):
            raise ct.WinError(ct.get_last_error())
        dx, dy = wt.UINT(96), wt.UINT(96)
        dpi(handle, 0, ct.byref(dx), ct.byref(dy))
        r = data.work
        return cls((r.left, r.top, r.right - r.left, r.bottom - r.top), max(96, dx.value))

    def px(self, dip: int) -> int:
        return (dip * self.dpi + 48) // 96

    def minimum_height(self, state: SubtitleViewState) -> int:
        return self.px(34 + 26 * (state.captions.layout == "double") + 20 * state.show_russian)

    def caption(self, state: SubtitleViewState, rect: Area | None = None) -> Area:
        left, top, width, height = self.work
        count = 2 if state.captions.layout == "double" else 1
        need = count * (state.chinese_font_size * 4 // 3 + 1) * 3 // 2
        if state.show_russian:
            need += state.russian_font_size * 4 // 3 * 14 // 10 + 5
        auto = max(self.px(48), self.px(need + 18))
        if rect is None:
            w = min(width, max(640, width * 80 // 100))
            rect = left + (width - w) // 2, top + height - auto - self.px(18), w, 0
        x, y, w, h = rect
        return fit_rectangle((x, y, max(520, w), max(h, self.minimum_height(state)) if h else auto),
                             self.work)

    def main(self, caption: Area, saved: Area | None) -> Area:
        left, top, w, h = self.work
        minimum_w, minimum_h = self.px(675), self.px(477)
        if saved:
            x, y, width, height = saved
            return fit_rectangle((x, y, max(width, minimum_w), max(height, minimum_h)), self.work)
        gap = self.px(12)
        y, available = top + gap, h - 2 * gap
        above = caption[1] - top - 2 * gap
        below = top + h - caption[1] - caption[3] - 2 * gap
        if max(above, below) >= minimum_h:
            available = max(above, below)
            if below > above:
                y = caption[1] + caption[3] + gap
        width = min(self.px(962), max(minimum_w, w - 2 * gap))
        height = min(self.px(746), max(minimum_h, available))
        return fit_rectangle((left + (w - width) // 2, y + (available - height) // 2,
                              width, height), self.work)

    def hit(self, area: Area, point: Point) -> int:
        x, y, w, h = area
        u, v = point[0] - x, point[1] - y
        if not (0 <= u < w and 0 <= v < h):
            return 0
        hor, ver = min(u, w - 1 - u), min(v, h - 1 - v)
        grip, corner = min(self.px(8), w // 4, h // 4), min(self.px(16), w // 3, h // 3)
        if hor < corner and ver < corner:
            if v < h // 2:
                return TOP_LEFT if u < w // 2 else TOP_RIGHT
            return BOTTOM_LEFT if u < w // 2 else BOTTOM_RIGHT
        if hor < grip:
            return LEFT if u < w // 2 else RIGHT
        if ver < grip:
            return TOP if v < h // 2 else BOTTOM
        return MOVE


@dataclass(frozen=True)
class Drag:
    """Every displacement is relative to the press, including at size limits."""
    rect: Area
    target: int
    start: Point
    screen: Screen
    auto_height: bool
    physical: bool

    def geometry(self, point: Point, minimum: int) -> Area:
        x, y, w, h = self.rect
        dx, dy = point[0] - self.start[0], point[1] - self.start[1]
        if self.target == MOVE:
            # Permit crossing a monitor seam. Clamp only on release.
            return x + dx, y + dy, w, h
        left, top, sw, sh = self.screen.work
        right, bottom = x + w, y + h
        if self.target in (LEFT, TOP_LEFT, BOTTOM_LEFT):
            x = max(left, min(x + dx, right - min(520, sw)))
        if self.target in (RIGHT, TOP_RIGHT, BOTTOM_RIGHT):
            right = min(left + sw, max(right + dx, x + min(520, sw)))
        if self.target in (TOP, TOP_LEFT, TOP_RIGHT):
            y = max(top, min(y + dy, bottom - min(minimum, sh)))
        if self.target in (BOTTOM, BOTTOM_LEFT, BOTTOM_RIGHT):
            bottom = min(top + sh, max(bottom + dy, y + min(minimum, sh)))
        return x, y, right - x, bottom - y
