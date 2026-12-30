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
        self.desktop_name = "RuZhNativeCheck" + uuid.uuid4().hex
        self.desktop = win32service.CreateDesktop(self.desktop_name, 0, 0x1ff, None)
        self.desktop.SetThreadDesktop()
        assert win32service.GetUserObjectInformation(win32service.OpenInputDesktop(0, False, 1), 2) != self.desktop_name
        assert win32service.GetUserObjectInformation(
            win32service.GetThreadDesktop(win32api.GetCurrentThreadId()), 2) == self.desktop_name
        self.exe = str(args.exe.resolve(strict=True))
        self.python = args.python
        self.demo_thread = self.python and not args.wav
        self.prefix = "RuZh.Python." if self.python else "RuZh.Native."
        self.options = (["live-overlay", "--replay", str(args.wav.resolve(strict=True)),
                         "--translation-device", args.mode] if args.wav else ["overlay-demo"])
        self.options += ["--language", args.lang, "--duration", "0",
                         "--auto-start" if args.cancel else "--no-auto-start"]
        if args.bilingual:
            self.options += ["--show-russian", "--text-outline", "--background-opacity", "0",
                             "--text-opacity", "0.8", "--russian-font-size", "31"]
        if self.python and args.exe.stem.lower() in {"python", "pythonw"}:
            # The Windows venv redirector starts a second PID. Launch the
            # interpreter itself so the probe tracks the actual window owner.
            locations = subprocess.check_output(
                [self.exe, "-B", "-c", "import sys,sysconfig;print(sys._base_executable);print(sysconfig.get_path('purelib'))"],
                text=True, encoding="utf-8", env={**self.env, "PYTHONIOENCODING": "utf-8"},
                creationflags=c.CREATE_NO_WINDOW).splitlines()
            self.exe, site_packages = locations
            self.exe = str(Path(self.exe).with_name("pythonw.exe").resolve(strict=True))
            self.env["PYTHONPATH"] = os.pathsep.join((str(Path(__file__).resolve().parents[1] / "src"), site_packages))
            self.options[:0] = ["-B", "-m", "live_subtitles"]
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

    def close(self):
        try:
            processes = psutil.Process(self.pid).children(recursive=True)
        except psutil.NoSuchProcess:
            processes = []
        if self.main and gui.IsWindow(self.main):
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
        if width < 835:
            offset = 225 if hide else 279
        else:
            offset = 265 if hide else 387
        self.click(width - offset, height - 40)

    def verify_idle_and_start(self):
        # No speech, input device or worker is required to show the overlay.
        main, cap = self.main, self.caption
        wait(lambda: gui.IsWindowVisible(main) and gui.IsWindowVisible(cap))
        process = psutil.Process(self.pid)
        children = [child.name() for child in process.children()]
        assert not children, children
        idle = fingerprint(cap)
        self.footer(hide=True)
        wait(lambda: not gui.IsWindowVisible(cap))
        self.footer(hide=True)
        wait(lambda: gui.IsWindowVisible(cap))
        assert fingerprint(cap) == idle
        self.send(c.SC_MINIMIZE)
        wait(lambda: gui.IsIconic(main))
        assert gui.IsWindowVisible(cap) and fingerprint(cap) == idle
        self.send(c.SC_RESTORE)
        wait(lambda: not gui.IsIconic(main))
        # A hidden window must stay hidden through the start transition.
        self.footer(hide=True)
        wait(lambda: not gui.IsWindowVisible(cap))
        self.key(c.VK_F8)
        if not self.demo_thread:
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
        full_height = height / scale - 80
        start = 64 if full_height < 450 else 92
        step = min(48, max(34, (full_height - start - 66) / 5))
        self.click(33, start + 3.5 * step - 2)
        self.click(width / scale * .44, 351)
        path = wait(lambda: next(self.root.glob("*.zip"), None))
        with ZipFile(path) as bundle:
            assert bundle.testzip() is None
            report = json.loads(bundle.read("summary.json"))
            assert report["threads_saved"] and not report["unreadable"]
            if self.python:
                assert any(b"Requested thread diagnostic" in bundle.read(n)
                           for n in bundle.namelist() if n.endswith(".log"))
            else:
                assert any(n.endswith("/threads.log") for n in bundle.namelist())
            if self.args.wav or self.python:
                name = report["latest_srt"]
                assert name
                assert any(set(row["subtitles"]) == {name, "russian/" + name} for row in report["recordings"])
        return path

    def run(self):
        self.handle, _, self.pid, _ = self.launch()
        try:
            self.main = wait(lambda: next((h for n, h in self.windows().items() if n.startswith(self.prefix + "Main")), None))
            self.caption = wait(lambda: self.windows().get(self.prefix + "Caption"))
            main, cap = self.main, self.caption
            style = gui.GetWindowLong(main, c.GWL_STYLE)
            ex = gui.GetWindowLong(main, c.GWL_EXSTYLE)
            assert ex & c.WS_EX_APPWINDOW and not ex & (c.WS_EX_TOPMOST | c.WS_EX_TOOLWINDOW)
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
                assert not self.demo_thread
                wait(lambda: psutil.Process(self.pid).children())
                return
            idle = self.verify_idle_and_start()
            first = fingerprint(cap)
            processes = psutil.Process(self.pid).children(recursive=True)
            if self.args.wav:
                assert any(p.name().lower() == "llama-server.exe" for p in processes)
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
                if self.demo_thread:
                    time.sleep(.5)
                else:
                    wait(lambda: not psutil.Process(self.pid).children())
                assert gui.IsWindowVisible(cap)
                last = fingerprint(cap)
                time.sleep(.3)
                assert fingerprint(cap) == last
                self.footer(hide=False)
                assert gui.IsWindowVisible(cap) and fingerprint(cap) == idle
                self.key(c.VK_F8)
                if self.demo_thread:
                    wait(lambda: fingerprint(cap) != idle)
                else:
                    wait(lambda: psutil.Process(self.pid).children())
                wait(lambda: gui.IsWindowVisible(cap))
            self.send(c.SC_MINIMIZE)
            wait(lambda: gui.IsIconic(main))
        finally:
            self.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", required=True, type=Path)
    parser.add_argument("--python", action="store_true", help="Check the Python EXE or a source interpreter")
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
