"""A small Windows message loop. Only the main HWND owns a taskbar button."""
from __future__ import annotations

import ctypes as ct
from ctypes import wintypes as wt
from pathlib import Path
import sys
from typing import Any, Callable

from ..diagnostic_logging import diagnostic_logger
from ..runtime_paths import is_frozen
from .desktop_geometry import Area, Screen
from .win32 import bind, load_library

P, I, U, W = ct.c_void_p, ct.c_int, ct.c_uint, ct.c_wchar_p
WP, LP = ct.c_size_t, ct.c_ssize_t
ref = ct.byref
WndProc = ct.WINFUNCTYPE(LP, P, U, WP, LP)


class WindowClass(ct.Structure):
    _fields_ = [("style", U), ("proc", WndProc), ("extra", I), ("window_extra", I),
                ("module", P), ("icon", P), ("cursor", P), ("background", P),
                ("menu", W), ("name", W)]


class Paint(ct.Structure):
    _fields_ = [("dc", P), ("erase", I), ("area", wt.RECT), ("restore", I),
                ("update", I), ("reserved", ct.c_byte * 32)]


class ColorDialog(ct.Structure):
    _fields_ = [("size", U), ("owner", P), ("instance", P), ("result", U),
                ("custom", P), ("flags", U), ("data", LP), ("hook", P), ("template", W)]


class Track(ct.Structure):
    _fields_ = [("size", U), ("flags", U), ("hwnd", P), ("hover_ms", U)]


user = load_library("user32", (
    ("SetProcessDpiAwarenessContext", I, (P,)),
    ("SetThreadDpiAwarenessContext", P, (P,)),
    ("GetDpiForWindow", U, (P,)), ("GetSystemMetricsForDpi", I, (I, U)),
    ("GetSystemMetrics", I, (I,)), ("GetKeyState", ct.c_short, (I,)),
    ("GetAsyncKeyState", ct.c_short, (I,)), ("GetCursorPos", I, (P,)),
    ("RegisterClassW", wt.ATOM, (P,)), ("UnregisterClassW", I, (W, P)),
    ("CreateWindowExW", P, (U, W, W, U, I, I, I, I, P, P, P, P)),
    ("DestroyWindow", I, (P,)), ("DefWindowProcW", LP, (P, U, WP, LP)),
    ("SendMessageW", LP, (P, U, WP, LP)), ("SetWindowTextW", I, (P, W)),
    ("IsWindow", I, (P,)), ("IsIconic", I, (P,)), ("IsZoomed", I, (P,)),
    ("ShowWindow", I, (P, I)), ("SetForegroundWindow", I, (P,)),
    ("SetWindowPos", I, (P, P, I, I, I, I, U)), ("GetWindowRect", I, (P, P)),
    ("GetClientRect", I, (P, P)), ("ClientToScreen", I, (P, P)),
    ("MonitorFromWindow", P, (P, U)), ("LoadImageW", P, (P, P, U, I, I, U)),
    ("LoadIconW", P, (P, P)), ("DestroyIcon", I, (P,)),
    ("LoadCursorW", P, (P, P)), ("SetCursor", P, (P,)),
    ("SetCapture", P, (P,)), ("GetCapture", P, ()), ("ReleaseCapture", I, ()),
    ("TrackMouseEvent", I, (P,)), ("MessageBoxW", I, (P, W, W, U)),
    ("BeginPaint", P, (P, P)), ("EndPaint", I, (P, P)),
    ("InvalidateRect", I, (P, P, I)), ("SetTimer", WP, (P, WP, U, P)),
    ("KillTimer", I, (P, WP)), ("PostQuitMessage", None, (I,)),
    ("GetMessageW", I, (P, P, U, U)), ("TranslateMessage", I, (P,)),
    ("DispatchMessageW", LP, (P,)),
))
_module = bind(ct.WinDLL("kernel32"), "GetModuleHandleW", P, W)(None)
_choose_color = bind(ct.WinDLL("comdlg32"), "ChooseColorW", I, P)
_dwm = bind(ct.WinDLL("dwmapi"), "DwmSetWindowAttribute", I, P, U, P, U)
MAIN_CLASS = "RuZh.Python.Main"
CAPTION_CLASS = "RuZh.Python.Caption"


def _bgr(rgb: int) -> int:
    return ((rgb & 255) << 16) | (rgb & 0xff00) | ((rgb >> 16) & 255)


def bounds(hwnd: int, client: bool = False) -> Area:
    area = wt.RECT()
    if not (user.GetClientRect if client else user.GetWindowRect)(hwnd, ref(area)):
        raise ct.WinError(ct.get_last_error())
    return area.left, area.top, area.right - area.left, area.bottom - area.top


def unpack(value: int) -> tuple[int, int]:
    return ct.c_short(value).value, ct.c_short(value >> 16).value


def cursor(ident: int) -> None:
    user.SetCursor(user.LoadCursorW(None, ident))


def release(hwnd: int) -> None:
    if user.GetCapture() == hwnd:
        user.ReleaseCapture()


def pressed() -> bool:
    return user.GetAsyncKeyState(2 if user.GetSystemMetrics(23) else 1) < 0


class WindowsHost:
    """All callbacks and COM objects stay on the thread running GetMessage."""

    def __init__(self) -> None:
        user.SetProcessDpiAwarenessContext(-4)
        self._previous_dpi = user.SetThreadDpiAwarenessContext(-4)
        self._proc = WndProc(self._dispatch)
        self._classes: list[str] = []
        self._icons: list[int] = []
        self._icon_dpi = 0
        self._custom = (U * 16)(*([0xffffff] * 16))
        self._timers: dict[int, Callable[[], None]] = {}
        self._next = 10
        self.main = self.caption = 0
        self.desktop: Any = None
        self.report_callback_exception: Callable[..., None] = sys.excepthook
        self.finished = False
        self._loop = False
        self._reporting = False

    def open(self, desktop, title: str, main: Area, caption: Area) -> None:
        for name in (MAIN_CLASS, CAPTION_CLASS):
            wc = WindowClass(0, self._proc, 0, 0, _module, None, user.LoadCursorW(None, 32512),
                             None, None, name)
            if not user.RegisterClassW(ref(wc)):
                raise ct.WinError(ct.get_last_error())
            self._classes.append(name)
        # WS_EX_APPWINDOW and a normal overlapped frame. The caption has NO
        # owner, otherwise Windows would hide it on minimize automatically.
        self.main = user.CreateWindowExW(0x40000, MAIN_CLASS, title, 0x00cf0000,
                                         *main, None, None, _module, None)
        if not self.main:
            raise ct.WinError(ct.get_last_error())
        # TOPMOST | LAYERED | TOOLWINDOW | NOACTIVATE with WS_POPUP only.
        self.caption = user.CreateWindowExW(0x08080088, CAPTION_CLASS, "", 0x80000000,
                                            *caption, None, None, _module, None)
        if not self.caption:
            raise ct.WinError(ct.get_last_error())
        _dwm(self.main, 20, ref(I(1)), 4)
        _dwm(self.main, 35, ref(U(_bgr(0x14171e))), 4)
        self.set_icons()
        self.desktop = desktop

    def set_icons(self) -> None:
        dpi = user.GetDpiForWindow(self.main)
        if dpi == self._icon_dpi:
            return
        old, self._icons, self._icon_dpi = self._icons, [], dpi
        path = W(str(Path(__file__).resolve().parents[3] / "native" / "subtitles.ico"))
        for slot, x, y in ((0, 49, 50), (1, 11, 12)):
            width, height = user.GetSystemMetricsForDpi(x, dpi), user.GetSystemMetricsForDpi(y, dpi)
            icon = (user.LoadImageW(_module, 1, 1, width, height, 0) if is_frozen()
                    else user.LoadImageW(None, ct.cast(path, P), 1, width, height, 0x10))
            if icon:
                self._icons.append(icon)
            user.SendMessageW(self.main, 0x80, slot, icon or user.LoadIconW(None, 32512))
        for icon in old:
            user.DestroyIcon(icon)

    def choose_color(self, value: str) -> str | None:
        dialog = ColorDialog(ct.sizeof(ColorDialog), self.main, None, _bgr(int(value[1:], 16)),
                             ct.cast(self._custom, P), 3)
        if _choose_color(ref(dialog)):
            return f"#{_bgr(dialog.result):06x}"
        return None

    def reveal(self) -> None:
        if not self.finished:
            user.ShowWindow(self.main, 9 if user.IsIconic(self.main) else 5)
            user.SetForegroundWindow(self.main)

    def after(self, ms: int, callback: Callable[[], None]) -> None:
        if not self.finished:
            self._next += 1
            if not user.SetTimer(self.main, self._next, max(1, ms), None):
                raise ct.WinError(ct.get_last_error())
            self._timers[self._next] = callback

    def _dispatch(self, hwnd: int, msg: int, w: int, l: int) -> int:
        try:
            if self.desktop is not None:
                if hwnd == self.main:
                    result = self._main(msg, w, l)
                else:
                    result = self.desktop.caption_message(msg, w, l)
                if result is not None:
                    return result
        except BaseException as exc:
            if not self._reporting:
                self._reporting = True
                try:
                    self.report_callback_exception(type(exc), exc, exc.__traceback__)
                except BaseException:
                    diagnostic_logger().exception("Could not report a Windows GUI error")
                finally:
                    self._reporting = False
            return 0
        return user.DefWindowProcW(hwnd, msg, w, l)

    def _main(self, msg: int, w: int, l: int) -> int | None:
        if msg == 0x24:  # WM_GETMINMAXINFO
            screen = Screen.at(bounds(self.main))
            info = ct.cast(l, ct.POINTER(wt.POINT))
            info[3] = wt.POINT(min(screen.px(675), screen.work[2]), min(screen.px(477), screen.work[3]))
        elif msg == 0x0f:  # WM_PAINT
            data = Paint()
            dc = user.BeginPaint(self.main, ref(data))
            try:
                if dc and self.desktop.surface:
                    self.desktop.surface.blit(dc)
            finally:
                user.EndPaint(self.main, ref(data))
        elif msg == 0x14:
            return 1
        elif msg == 0x113:  # WM_TIMER, disarm before invoking nested dialogs
            callback = self._timers.pop(w, None)
            if callback:
                user.KillTimer(self.main, w)
                callback()
        elif msg in (0x10, 0x16) and (msg == 0x10 or w):
            self.desktop.runtime.close()
        elif msg == 0x11:
            return 1
        elif msg == 0x2e0:  # WM_DPICHANGED
            rc = ct.cast(l, ct.POINTER(wt.RECT)).contents
            user.SetWindowPos(self.main, None, rc.left, rc.top, rc.right - rc.left, rc.bottom - rc.top, 0x14)
            self.set_icons()
            self.desktop.monitors()
        elif msg in (0x7e, 0x1a):
            self.desktop.monitors()
        elif msg in (3, 5):  # WM_MOVE / WM_SIZE
            self.desktop.resized()
        else:
            return self.desktop.main_message(msg, w, l)
        return 0

    def mainloop(self) -> None:
        self._loop = True
        message = wt.MSG()
        try:
            while True:
                result = user.GetMessageW(ref(message), None, 0, 0)
                if result == -1:
                    raise ct.WinError(ct.get_last_error())
                if not result:
                    break
                user.TranslateMessage(ref(message))
                user.DispatchMessageW(ref(message))
        finally:
            self._loop = False

    def destroy(self) -> None:
        if self.finished:
            return
        self.finished = True
        desktop, self.desktop = self.desktop, None
        for key in self._timers:
            user.KillTimer(self.main, key)
        self._timers.clear()
        for hwnd in (self.caption, self.main):
            if hwnd and user.IsWindow(hwnd):
                user.DestroyWindow(hwnd)
        if desktop:
            desktop.dispose()
        for icon in self._icons:
            user.DestroyIcon(icon)
        for name in reversed(self._classes):
            user.UnregisterClassW(name, _module)
        if self._previous_dpi:
            user.SetThreadDpiAwarenessContext(self._previous_dpi)
        self.report_callback_exception = sys.excepthook
        if self._loop:
            user.PostQuitMessage(0)
