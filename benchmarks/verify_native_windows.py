"""Verify the real native two-window app on a private, never-activated desktop.

Requires pywin32 and psutil. With --wav, feed 16 kHz mono audio at wall-clock
speed instead of opening a microphone. A fresh --work folder isolates all
settings, logs, SRT and exports. No screenshots or system-wide input.
"""
from __future__ import annotations

import argparse
import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import subprocess
import time
import uuid
from zipfile import ZipFile

import psutil
import win32api
import win32con as c
import win32event
import win32gui as gui
import win32process
import win32service

user = ctypes.WinDLL("user32", use_last_error=True)
user.PrintWindow.argtypes = [wintypes.HWND, wintypes.HDC, wintypes.UINT]
user.GetDpiForWindow.argtypes = [wintypes.HWND]


def wait(test, timeout=10):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if value := test():
            return value
        time.sleep(.05)
    raise AssertionError(f"Timeout waiting for {test!r}")


def fingerprint(hwnd):
    """Compare the actual layered-window pixels in memory."""
    import win32ui  # MFC creates a thread window. Import only after desktop isolation.
    _, _, width, height = gui.GetClientRect(hwnd)
    dc = gui.GetDC(hwnd)
    src = win32ui.CreateDCFromHandle(dc)
    mem = src.CreateCompatibleDC()
    bitmap = win32ui.CreateBitmap()
    bitmap.CreateCompatibleBitmap(src, width, height)
    old = mem.SelectObject(bitmap)
    try:
        assert user.PrintWindow(hwnd, mem.GetSafeHdc(), 3)
        data = bitmap.GetBitmapBits(True)
        assert len(set(data)) > 2
        return hash(data)
    finally:
        mem.SelectObject(old)
        gui.DeleteObject(bitmap.GetHandle())
        mem.DeleteDC()
        src.DeleteDC()
        gui.ReleaseDC(hwnd, dc)


class Probe:
    def __init__(self, args):
        self.args = args
        self.root = args.work.resolve()
        self.root.mkdir(parents=True)
        self.env = {**os.environ, "RU_ZH_DATA": str(self.root),
                    "RU_ZH_SUBTITLES": str(self.root / "subtitles"),
                    "RU_ZH_DOWNLOADS": str(self.root)}
        if args.home:
            self.env["RU_ZH_HOME"] = str(args.home.resolve())
        else:
            self.env.pop("RU_ZH_HOME", None)
        self.env.pop("RU_ZH_TRANSLATION_DEVICE", None)
        self.env.pop("RU_ZH_UI_DPI", None)
        self.desktop_name = "RuZhNativeCheck" + uuid.uuid4().hex
        self.desktop = win32service.CreateDesktop(self.desktop_name, 0, 0x1ff, None)
        self.desktop.SetThreadDesktop()
        assert win32service.GetUserObjectInformation(win32service.OpenInputDesktop(0, False, 1), 2) != self.desktop_name
        assert win32service.GetUserObjectInformation(
            win32service.GetThreadDesktop(win32api.GetCurrentThreadId()), 2) == self.desktop_name
        self.exe = str(args.exe.resolve(strict=True))
        self.options = (["live-overlay", "--replay", str(args.wav.resolve(strict=True)),
                         "--translation-device", args.mode] if args.wav else ["overlay-demo"])
        self.options += ["--language", args.lang, "--duration", "0",
                         "--auto-start" if args.cancel else "--no-auto-start"]
        if args.bilingual:
            self.options += ["--show-russian", "--text-outline", "--background-opacity", "0",
                             "--text-opacity", "0.8", "--russian-font-size", "31"]
        self.main = self.caption = 0

    def launch(self):
        si = win32process.STARTUPINFO()
        si.lpDesktop = self.desktop_name
        return win32process.CreateProcess(self.exe, subprocess.list2cmdline([self.exe, *self.options]),
                                          None, None, False, c.CREATE_NO_WINDOW, self.env, None, si)

    def windows(self):
        try:
            return {gui.GetClassName(h): int(h) for h in self.desktop.EnumDesktopWindows()
                    if win32process.GetWindowThreadProcessId(h)[1] == self.pid}
        except win32service.error as exc:
            if exc.winerror:
                raise
            return {}

    def send(self, command):
        gui.PostMessage(self.main, c.WM_SYSCOMMAND, command, 0)

    def close(self, *, button=False):
        try:
            processes = psutil.Process(self.pid).children(recursive=True)
        except psutil.NoSuchProcess:
            processes = []
        if button and self.main and gui.IsWindow(self.main):
            self.window_control(close=True)
        elif self.main and gui.IsWindow(self.main):
            self.send(c.SC_CLOSE)
        if win32event.WaitForSingleObject(self.handle, 13000) != 0:
            win32process.TerminateProcess(self.handle, 1)
            raise AssertionError("Main window failed to close")
        assert win32process.GetExitCodeProcess(self.handle) == 0
        assert not psutil.wait_procs(processes, timeout=5)[1], "descendant leaked after close"

    def key(self, key):
        gui.PostMessage(self.main, c.WM_KEYDOWN, key, 0)
        gui.PostMessage(self.main, c.WM_KEYUP, key, 0)

    def click(self, x, y):
        scale = user.GetDpiForWindow(self.main) / 96
        point = (round(y * scale) << 16) | round(x * scale)
        gui.PostMessage(self.main, c.WM_MOUSEMOVE, 0, point)
        gui.PostMessage(self.main, c.WM_LBUTTONDOWN, 1, point)
        gui.PostMessage(self.main, c.WM_LBUTTONUP, 0, point)
        time.sleep(.25)

    @staticmethod
    def pack(x, y):
        return ((y & 65535) << 16) | (x & 65535)

    def drag(self, xpart, ypart, dx, dy, expected_hit):
        cap = self.caption
        left, top, right, bottom = gui.GetWindowRect(cap)
        x = {-1: left + 2, 0: (left + right) // 2, 1: right - 3}[xpart]
        y = {-1: top + 2, 0: (top + bottom) // 2, 1: bottom - 3}[ypart]
        point = self.pack(x, y)
        hit = gui.SendMessage(cap, c.WM_NCHITTEST, 0, point)
        assert hit == expected_hit, (hit, expected_hit)
        assert gui.SendMessage(cap, c.WM_MOUSEACTIVATE, cap, self.pack(hit, c.WM_NCLBUTTONDOWN)) == c.MA_NOACTIVATE
        gui.SendMessage(cap, c.WM_NCLBUTTONDOWN, hit, point)
        moving = hit == c.HTCAPTION
        for fraction in (.5, 1.):
            sx, sy = round(dx * fraction), round(dy * fraction)
            origin = gui.ScreenToClient(cap, (x + sx, y + sy))
            gui.SendMessage(cap, c.WM_MOUSEMOVE, c.MK_LBUTTON, self.pack(*origin))
            expected = (left + (sx if moving or xpart == -1 else 0),
                        top + (sy if moving or ypart == -1 else 0),
                        right + (sx if moving or xpart == 1 else 0),
                        bottom + (sy if moving or ypart == 1 else 0))
            wait(lambda expected=expected: gui.GetWindowRect(cap) == expected, 3)
        origin = gui.ScreenToClient(cap, (x + dx, y + dy))
        gui.SendMessage(cap, c.WM_LBUTTONUP, 0, self.pack(*origin))
        assert gui.GetWindowRect(cap) == expected

    def verify_drag(self, slide):
        # Start with an upward move so there is room to test the lower edge.
        # Every pair of opposite resizes returns the window to its starting size.
        initial = gui.GetWindowRect(self.caption)
        shift = min(64, initial[1] // 2)
        assert shift > 8
        self.drag(0, 0, 0, -shift, c.HTCAPTION)
        for x, y, hit in [
                (-1, 0, c.HTLEFT), (1, 0, c.HTRIGHT), (0, -1, c.HTTOP), (0, 1, c.HTBOTTOM),
                (-1, -1, c.HTTOPLEFT), (1, -1, c.HTTOPRIGHT),
                (-1, 1, c.HTBOTTOMLEFT), (1, 1, c.HTBOTTOMRIGHT)]:
            # Shrink then restore. Orthogonal movement must be ignored.
            dx, dy = (-x * 8 if x else 4), (-y * 6 if y else 4)
            for sign in [1, -1]:
                self.drag(x, y, dx * sign, dy * sign, hit)
                assert gui.GetActiveWindow() == slide
                assert gui.IsIconic(self.main) and gui.IsWindowVisible(self.caption)
        self.drag(0, 0, 0, shift, c.HTCAPTION)
        assert gui.GetWindowRect(self.caption) == initial

    def footer(self, *, hide):
        _, _, width, height = gui.GetClientRect(self.main)
        scale = user.GetDpiForWindow(self.main) / 96
        width, height = width / scale, height / scale
        rail = 56 if width < 770 else (176 if self.args.lang == "zh" else 216)
        content = width - rail - 32
        if width < 770 or content < 648:
            run, clear, toggle = 168, 56, 56
        else:
            usable = (content - 16) / 2 - 32
            run = min(196, max(116, usable * .405))
            share = {"zh": .46, "ru": .50, "en": .38}[self.args.lang]
            clear = round((usable - run) * share)
            toggle = usable - run - clear
        offset = 32 + run + (toggle * .5 if hide else toggle + 16 + clear * .5)
        self.click(width - offset, height - 44)

    def window_control(self, *, close=False):
        scale = user.GetDpiForWindow(self.main) / 96
        width = gui.GetClientRect(self.main)[2] / scale
        self.click(width - (37 if close else 78), 38)

    def verify_custom_frame(self):
        # No separate title strip, even though the system menu and minimize
        # styles are still present for the taskbar and keyboard.
        main = self.main
        x, y, right, bottom = gui.GetWindowRect(main)
        w, h = right - x, bottom - y
        assert gui.ClientToScreen(main, (0, 0)) == (x, y)
        assert gui.GetClientRect(main) == (0, 0, w, h)
        dpi = user.GetDpiForWindow(main) / 96
        inset = round(10 * dpi)
        for dx, dy, zone in (
                (w // 3, round(36 * dpi), c.HTCAPTION),
                (w - round(78 * dpi), round(38 * dpi), c.HTCLIENT),
                (w - round(37 * dpi), round(38 * dpi), c.HTCLIENT),
                (3, h // 2, c.HTLEFT), (w-4, h // 2, c.HTRIGHT),
                (w // 2, 3, c.HTTOP), (w // 2, h-4, c.HTBOTTOM),
                (inset, inset, c.HTTOPLEFT), (w-inset, inset, c.HTTOPRIGHT),
                (inset, h-inset, c.HTBOTTOMLEFT), (w-inset, h-inset, c.HTBOTTOMRIGHT)):
            actual = gui.SendMessage(main, c.WM_NCHITTEST, 0, self.pack(x+dx, y+dy))
            assert actual == zone, (dx, dy, actual, zone)

    def shortcut(self, key):
        """Set only the isolated window queue's modifier state, never system input."""
        current = win32api.GetCurrentThreadId()
        thread, pid = win32process.GetWindowThreadProcessId(self.main)
        assert pid == self.pid and self.main in self.windows().values()
        snapshot = (ctypes.c_ubyte * 256)()
        pressed = (ctypes.c_ubyte * 256)()
        assert user.AttachThreadInput(current, thread, True)
        try:
            assert user.GetKeyboardState(snapshot)
            try:
                pressed[c.VK_CONTROL] = pressed[c.VK_LCONTROL] = 128
                assert user.SetKeyboardState(pressed)
                gui.SendMessage(self.main, c.WM_KEYDOWN, key, 0)
                gui.SendMessage(self.main, c.WM_KEYUP, key, 0)
            finally:
                assert user.SetKeyboardState(snapshot)
        finally:
            assert user.AttachThreadInput(current, thread, False)

    def verify_pages(self):
        # Keyboard navigation must not show, hide, move or resize the overlay.
        before = gui.GetWindowRect(self.caption)
        present = gui.IsWindowVisible(self.caption)
        self.shortcut(0xBF)  # Ctrl + /
        self.verify_custom_frame()
        self.shortcut(0xBC)  # Ctrl + ,
        self.verify_custom_frame()
        assert gui.GetWindowRect(self.caption) == before
        assert gui.IsWindowVisible(self.caption) == present

    def appearance(self, *, test_keyboard=False):
        """Exercise the real popover without changing the caller's desktop or prefs."""
        main = self.main
        height = gui.GetClientRect(main)[3] / (user.GetDpiForWindow(main) / 96)
        windows = [gui.GetWindowRect(h) for h in (main, self.caption)]

        def press(key):
            gui.SendMessage(main, c.WM_KEYDOWN, key, 0)
            gui.SendMessage(main, c.WM_KEYUP, key, 0)

        before = fingerprint(main)
        self.click(36, height - 156)
        self.click(105, height - 298)  # Light
        light = fingerprint(main)
        self.click(85, height - 217)   # Blue
        assert light != fingerprint(main)
        press(c.VK_ESCAPE)
        assert not gui.IsIconic(main)
        self.shortcut(0xBC)  # Clear keyboard focus.
        assert before != fingerprint(main)
        if test_keyboard:
            # The five page buttons are followed by the appearance button.
            for _ in range(6):
                press(c.VK_TAB)
            press(c.VK_RETURN)
            for key in [c.VK_RIGHT, c.VK_DOWN, c.VK_LEFT, c.VK_ESCAPE]:
                press(key)
            self.shortcut(0xBC)
            gui.SendMessage(main, 0x02a3, 0, 0)  # WM_MOUSELEAVE
            assert not gui.IsIconic(main) and before == fingerprint(main)
        assert windows == [gui.GetWindowRect(h) for h in (main, self.caption)]

    def verify_idle_and_start(self):
        # No speech, input device or worker is required to show the overlay.
        main, cap = self.main, self.caption
        wait(lambda: gui.IsWindowVisible(main) and gui.IsWindowVisible(cap))
        process = psutil.Process(self.pid)
        assert not process.children()
        idle = fingerprint(cap)
        self.verify_pages()
        self.appearance(test_keyboard=True)
        assert fingerprint(cap) == idle
        # Numeric shortcuts no longer change the window style.
        first = fingerprint(main)
        for key in "1234":
            self.shortcut(ord(key))
            assert fingerprint(main) == first
        self.footer(hide=True)
        wait(lambda: not gui.IsWindowVisible(cap))
        self.footer(hide=True)
        wait(lambda: gui.IsWindowVisible(cap))
        assert fingerprint(cap) == idle
        self.window_control()
        wait(lambda: gui.IsIconic(main))
        assert gui.IsWindowVisible(cap) and fingerprint(cap) == idle
        self.send(c.SC_RESTORE)
        wait(lambda: not gui.IsIconic(main))
        # A hidden window must stay hidden through the start transition.
        self.footer(hide=True)
        wait(lambda: not gui.IsWindowVisible(cap))
        self.verify_pages()
        self.key(c.VK_F8)
        wait(lambda: process.children())
        assert not gui.IsWindowVisible(cap)
        self.footer(hide=True)
        wait(lambda: gui.IsWindowVisible(cap))
        wait(lambda: fingerprint(cap) != idle, 90)
        return idle

    def verify_slide(self, first):
        # This non-input desktop has no shell. Check the caption's hit test,
        # Z order and activation directly while a new caption is painted.
        width, height = win32api.GetSystemMetrics(0), win32api.GetSystemMetrics(1)
        slide = gui.CreateWindowEx(c.WS_EX_TOOLWINDOW, "Static", "Slide fixture", c.WS_POPUP | c.WS_VISIBLE,
                                   0, 0, width, height, 0, 0, 0, None)
        try:
            gui.SetWindowPos(slide, c.HWND_TOP, 0, 0, width, height, c.SWP_SHOWWINDOW)
            gui.SetActiveWindow(slide)
            left, top, right, bottom = gui.GetWindowRect(self.caption)
            point = (((top + bottom) // 2 & 65535) << 16) | ((left + right) // 2 & 65535)
            assert gui.SendMessage(self.caption, c.WM_NCHITTEST, 0, point) == c.HTCAPTION
            self.verify_drag(slide)
            wait(lambda: fingerprint(self.caption) != first, 30)
            order = list(map(int, self.desktop.EnumDesktopWindows()))
            assert order.index(self.caption) < order.index(slide)
            assert gui.GetActiveWindow() == slide
        finally:
            gui.DestroyWindow(slide)

    def export(self):
        # The same offsets are used by the control panel's logical DPI layout.
        _, _, width, height = gui.GetClientRect(self.main)
        scale = user.GetDpiForWindow(self.main) / 96
        step = min(48, max(32, (height / scale - 88 - 72 - 100) / 5))
        self.click(36, 72 + 3.5 * step - 2)
        self.click(width / scale * .44, 351)
        path = wait(lambda: next(self.root.glob("*.zip"), None))
        with ZipFile(path) as bundle:
            assert bundle.testzip() is None
            report = json.loads(bundle.read("summary.json"))
            assert report["threads_saved"] and not report["unreadable"]
            assert any(n.endswith("/threads.log") for n in bundle.namelist())
            if self.args.wav:
                name = report["latest_srt"]
                assert name
                assert any(set(row["subtitles"]) == {name, "russian/" + name} for row in report["recordings"])
        return path

    def run(self):
        close_button = False
        self.handle, _, self.pid, _ = self.launch()
        try:
            self.main = wait(lambda: next((h for n, h in self.windows().items() if n.startswith("RuZh.Native.Main.")), None))
            self.caption = wait(lambda: self.windows().get("RuZh.Native.Caption"))
            main, cap = self.main, self.caption
            style = gui.GetWindowLong(main, c.GWL_STYLE)
            ex = gui.GetWindowLong(main, c.GWL_EXSTYLE)
            assert ex & c.WS_EX_APPWINDOW and ex & c.WS_EX_LAYERED
            assert not ex & (c.WS_EX_TOPMOST | c.WS_EX_TOOLWINDOW)
            assert style & c.WS_MINIMIZEBOX and style & c.WS_SYSMENU and style & c.WS_CAPTION
            assert not gui.GetWindow(main, c.GW_OWNER)
            modules = {Path(mm.path).name.lower() for mm in psutil.Process(self.pid).memory_maps()}
            assert {"d2d1.dll", "dwrite.dll"} <= modules
            assert gui.SendMessage(main, c.WM_GETICON, c.ICON_SMALL, 0)
            assert gui.SendMessage(main, c.WM_GETICON, c.ICON_BIG, 0)
            ex = gui.GetWindowLong(cap, c.GWL_EXSTYLE)
            for flag in [c.WS_EX_TOPMOST, c.WS_EX_LAYERED, c.WS_EX_TOOLWINDOW, 0x08000000]:
                assert ex & flag
            assert not ex & (c.WS_EX_APPWINDOW | c.WS_EX_TRANSPARENT)
            assert not gui.GetMenu(cap) and not gui.GetWindow(cap, c.GW_OWNER)
            assert not gui.GetWindow(cap, c.GW_CHILD)
            if self.args.cancel:
                wait(lambda: psutil.Process(self.pid).children())
                return
            idle = self.verify_idle_and_start()
            first = fingerprint(cap)
            processes = psutil.Process(self.pid).children(recursive=True)
            if self.args.wav:
                assert any(p.name().lower() == "llama-server.exe" for p in processes)
            self.verify_pages()
            self.appearance()
            assert processes and all(p.is_running() for p in processes)
            self.send(c.SC_MINIMIZE)
            wait(lambda: gui.IsIconic(main))
            assert gui.IsWindowVisible(cap) and not gui.IsIconic(cap)
            self.verify_slide(first)
            assert gui.IsIconic(main)
            assert all(p.is_running() for p in processes)
            self.send(c.SC_RESTORE)
            wait(lambda: not gui.IsIconic(main))
            self.send(c.SC_MINIMIZE)
            wait(lambda: gui.IsIconic(main))
            second, *_ = self.launch()
            assert win32event.WaitForSingleObject(second, 6000) == 0
            assert win32process.GetExitCodeProcess(second) == 0
            wait(lambda: not gui.IsIconic(main))
            assert gui.IsWindowVisible(cap)
            if self.args.wav:
                # A Russian preview can appear several seconds before the
                # first committed bilingual cue, particularly on CPU.
                wait(lambda: any(p.stat().st_size > 0 for p in (self.root / "subtitles").glob("*.srt")), 45)
            self.export()
            if not self.args.wav:
                self.key(c.VK_F8)
                wait(lambda: not psutil.Process(self.pid).children())
                assert gui.IsWindowVisible(cap)
                last = fingerprint(cap)
                time.sleep(.3)
                assert fingerprint(cap) == last
                self.footer(hide=False)
                assert gui.IsWindowVisible(cap) and fingerprint(cap) == idle
                self.key(c.VK_F8)
                wait(lambda: psutil.Process(self.pid).children())
                wait(lambda: gui.IsWindowVisible(cap))
            if self.args.bilingual:
                close_button = True
            else:
                self.send(c.SC_MINIMIZE)
                wait(lambda: gui.IsIconic(main))
        finally:
            self.close(button=close_button)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", required=True, type=Path)
    parser.add_argument("--work", required=True, type=Path)
    parser.add_argument("--home", type=Path)
    parser.add_argument("--wav", type=Path)
    parser.add_argument("--cancel", action="store_true")
    parser.add_argument("--bilingual", action="store_true", help="Exercise transparent outlined text and early Russian previews")
    parser.add_argument("--mode", choices=("cpu", "auto", "shared"), default="auto")
    parser.add_argument("--lang", choices=("zh", "en", "ru"), default="zh")
    user.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    Probe(parser.parse_args()).run()
    print("Window and process checks passed.")
