"""Keep ordinary overlay interactions out of the presentation's keyboard focus."""
from __future__ import annotations

import ctypes
from ctypes import wintypes
from functools import cache

from .win32 import load_library, window_api


WM_MOUSEACTIVATE = 0x0021
WM_NCLBUTTONDOWN = 0x00A1
WM_NCLBUTTONUP = 0x00A2
WM_GETMINMAXINFO = 0x0024
WM_CANCELMODE = 0x001F
WM_NCDESTROY = 0x0082
WM_MOUSEMOVE = 0x0200
WM_LBUTTONUP = 0x0202
WM_CAPTURECHANGED = 0x0215
MK_LBUTTON = 1
MA_NOACTIVATE = 3
HTCLIENT, HTCAPTION = 1, 2
# HTLEFT through HTBOTTOMRIGHT. Deliberately exclude all system buttons.
_EDGES = dict(enumerate(("w", "e", "n", "nw", "ne", "s", "sw", "se"), 10))
_DRAG_HITS = {HTCAPTION, *_EDGES}
_KEEP_FOCUS = 0x0004 | 0x0010 | 0x0200  # NOZORDER | NOACTIVATE | NOOWNERZORDER


class _MinMaxInfo(ctypes.Structure):
    _fields_ = [
        ("reserved", wintypes.POINT), ("max_size", wintypes.POINT), ("max_position", wintypes.POINT),
        ("min_track", wintypes.POINT), ("max_track", wintypes.POINT),
    ]


def _point(packed):
    # Both halves are signed, including on displays left/above the primary.
    return wintypes.POINT(ctypes.c_short(packed).value, ctypes.c_short(packed >> 16).value)


class _FrameDrag:
    """Handle inactive title/edge drags without entering the activating system move loop."""

    def __init__(self, user):
        self.user = user
        self.hwnd = None

    def begin(self, hwnd, hit, packed):
        self.end()
        rect, limits = wintypes.RECT(), _MinMaxInfo()
        if not self.user.GetWindowRect(hwnd, ctypes.byref(rect)):
            return
        # Ask Tk for the current monitor's minimum including the native frame.
        self.user.SendMessageW(hwnd, WM_GETMINMAXINFO, 0, ctypes.addressof(limits))
        self.user.SetCapture(hwnd)
        if self.user.GetCapture() == hwnd:
            self.origin, self.rect, self.minimum = _point(packed), rect, limits.min_track
            self.edge = _EDGES.get(hit, "")
            self.hwnd = hwnd

    def move(self, packed):
        pointer = _point(packed)
        if self.user.GetCapture() != self.hwnd or not self.user.ClientToScreen(self.hwnd, ctypes.byref(pointer)):
            self.end()
            return
        dx, dy = pointer.x - self.origin.x, pointer.y - self.origin.y
        r, edge = self.rect, self.edge
        left, top, right, bottom = r.left, r.top, r.right, r.bottom
        if not edge:
            left, top, right, bottom = left + dx, top + dy, right + dx, bottom + dy
        if "w" in edge:
            left = min(left + dx, right - self.minimum.x)
        if "e" in edge:
            right = max(right + dx, left + self.minimum.x)
        if "n" in edge:
            top = min(top + dy, bottom - self.minimum.y)
        if "s" in edge:
            bottom = max(bottom + dy, top + self.minimum.y)
        if not self.user.SetWindowPos(self.hwnd, None, left, top, right - left, bottom - top, _KEEP_FOCUS):
            self.end()

    def end(self):
        hwnd, self.hwnd = self.hwnd, None
        if hwnd and self.user.GetCapture() == hwnd:
            self.user.ReleaseCapture()

    def handle(self, hwnd, message, wparam, lparam):
        if message == WM_MOUSEACTIVATE:
            # Tk can return MA_ACTIVATE even on a NOACTIVATE popup. Keep the
            # click (including its first press) without passing focus to Tk.
            hit = lparam & 0xffff
            if hit == HTCLIENT or hit in _DRAG_HITS:
                return MA_NOACTIVATE
        if (message == WM_NCLBUTTONDOWN and wparam in _DRAG_HITS
                and self.user.GetForegroundWindow() != hwnd and not self.user.IsZoomed(hwnd)):
            self.begin(hwnd, wparam, lparam)
            return 0
        if self.hwnd == hwnd:
            if message == WM_MOUSEMOVE and wparam & MK_LBUTTON:
                try:
                    self.move(lparam)
                except OSError:
                    self.end()
                return 0
            if message in (WM_LBUTTONUP, WM_NCLBUTTONUP, WM_MOUSEMOVE, WM_CAPTURECHANGED, WM_CANCELMODE, WM_NCDESTROY):
                self.end()
                if message in (WM_LBUTTONUP, WM_NCLBUTTONUP):
                    return 0
        return None


@cache
def _pointer_subclass():
    """Keep the callback alive across Tk wrapper recreation. Never call Tk from it."""
    hwnd = wintypes.HWND
    proc = ctypes.WINFUNCTYPE(
        ctypes.c_ssize_t, hwnd, wintypes.UINT, wintypes.WPARAM,
        wintypes.LPARAM, ctypes.c_size_t, ctypes.c_size_t,
    )
    api = load_library("comctl32", (
        ("SetWindowSubclass", wintypes.BOOL, (hwnd, proc, ctypes.c_size_t, ctypes.c_size_t)),
        ("RemoveWindowSubclass", wintypes.BOOL, (hwnd, proc, ctypes.c_size_t)),
        ("DefSubclassProc", ctypes.c_ssize_t, (hwnd, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)),
    ))
    drag = _FrameDrag(window_api(
        ("GetForegroundWindow", hwnd, ()),
        ("IsZoomed", wintypes.BOOL, (hwnd,)),
        ("GetWindowRect", wintypes.BOOL, (hwnd, ctypes.POINTER(wintypes.RECT))),
        ("ClientToScreen", wintypes.BOOL, (hwnd, ctypes.POINTER(wintypes.POINT))),
        ("SetCapture", hwnd, (hwnd,)),
        ("GetCapture", hwnd, ()),
        ("ReleaseCapture", wintypes.BOOL, ()),
        ("SendMessageW", ctypes.c_ssize_t, (hwnd, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)),
    ))

    @proc
    def on_message(handle, message, wparam, lparam, subclass_id, _data):
        if message == WM_NCDESTROY:
            api.RemoveWindowSubclass(handle, on_message, subclass_id)
        result = drag.handle(handle, message, wparam, lparam)
        if result is not None:
            return result
        return api.DefSubclassProc(handle, message, wparam, lparam)

    return api, on_message


def keep_pointer_focus(hwnd: int) -> None:
    """Install once per wrapper. Reusing the proc/id pair updates in place."""
    api, callback = _pointer_subclass()
    if not api.SetWindowSubclass(hwnd, callback, 1, 0):
        raise OSError("Could not disable mouse activation for the subtitle window.")
