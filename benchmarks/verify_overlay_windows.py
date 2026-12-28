"""Exercise only synthetic windows, on a private, never-switched Win32 desktop.

Run with PYTHONPATH=src, e.g. python -B benchmarks/verify_overlay_windows.py
from the project root and pywin32 installed. --powerpoint also
uses psutil and an installed 64-bit Office. The default slide is a same-thread
full-screen stand-in, sensitive to unintended Tk focus changes. --baseline
reports old-version failures for comparison. No Explorer, global input or
claim of real foreground/taskbar visibility if GetForegroundWindow is null.
"""
from __future__ import annotations

import argparse
import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import tkinter as tk
import uuid

import win32api
import win32con as C
import win32event
import win32gui as gui
import win32process as proc
import win32service as service

from live_subtitles import __version__
from live_subtitles.gui.dpi import configure_dpi
from live_subtitles.gui.overlay import SubtitleOverlay
from live_subtitles.gui.single_instance import acquire_instance
from live_subtitles.gui.state import SubtitleEntry, SubtitleViewState


class Desktop:
    def __init__(self):
        self.name = "SubtitleProbe" + uuid.uuid4().hex
        self.handle = service.CreateDesktop(self.name, 0, 0x1ff, None)
        self.handle.SetThreadDesktop()
        self.check()

    def check(self):
        thread = service.GetThreadDesktop(win32api.GetCurrentThreadId())
        active = service.OpenInputDesktop(0, False, 1)
        if (service.GetUserObjectInformation(thread, 2) != self.name
                or service.GetUserObjectInformation(active, 2) == self.name):
            raise RuntimeError("The probe requires an isolated, non-input desktop.")

    def windows(self, pid):
        self.check()
        return [int(h) for h in self.handle.EnumDesktopWindows()
                if proc.GetWindowThreadProcessId(h)[1] == pid and gui.IsWindowVisible(h)]


class GuiThread(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD), ("flags", wintypes.DWORD),
        ("active", wintypes.HWND), ("focus", wintypes.HWND),
        ("unused", wintypes.HWND * 4), ("caret", wintypes.RECT),
    ]


class TitleBarInfo(ctypes.Structure):
    _fields_ = [
        ("size", wintypes.DWORD), ("bar", wintypes.RECT),
        ("states", wintypes.DWORD * 6), ("buttons", wintypes.RECT * 6),
    ]


def wrapper(widget):
    return gui.GetAncestor(widget.winfo_id(), C.GA_ROOT)


def check_relaunch(desktop, overlay):
    # Use the application's real activation protocol with a fresh namespace.
    lease = acquire_instance(desktop.name)
    try:
        si = proc.STARTUPINFO()
        si.lpDesktop = desktop.name
        code = ("from live_subtitles.gui.single_instance import acquire_instance; "
                f"raise SystemExit(int(acquire_instance('{desktop.name}', timeout=5).primary))")
        handle, *_ = proc.CreateProcess(
            sys.executable, subprocess.list2cmdline([sys.executable, "-B", "-c", code]),
            None, None, False, C.CREATE_NO_WINDOW, None, None, si,
        )
        for _ in range(250):
            if lease.take_activation():
                overlay.reveal()
                overlay.root.update()
                break
            time.sleep(.02)
        else:
            raise RuntimeError("Duplicate launcher did not request reveal.")
        assert win32event.WaitForSingleObject(handle, 5000) == 0
        assert proc.GetExitCodeProcess(handle) == 0
        assert not gui.IsIconic(wrapper(overlay.root))
        assert overlay.settings_panel.is_visible() and overlay.state.opacity == 0
    finally:
        lease.close()


class Probe:
    def __init__(self, desktop):
        self.desktop = desktop
        self.root = tk.Tk()
        self.errors = []
        self.root.report_callback_exception = lambda *exc: self.errors.append(exc[1])
        self.state = SubtitleViewState(position="floating", auto_start=False)
        self.state.add_subtitle(SubtitleEntry(1, "Тест", "测试", 1., .1, .2))
        self.state.reading.advance(1.)
        self.starts, self.stops, self.exits = [], [], []
        self.overlay = SubtitleOverlay(
            self.root, self.state, on_start=lambda: self.starts.append(True), on_stop=lambda: self.stops.append(True),
            on_clear=self.state.clear, on_exit=lambda: self.exits.append(True),
        )
        self.root.geometry("960x240+60+180")
        self.root.update()
        self.timestamp = 0
        self.failures = []
        self.activations = []
        bar = self.overlay.windows.taskbar
        activate = bar.activate

        def record(root):
            self.activations.append(wrapper(root))
            activate(root)

        bar.activate = record

    def shell(self, label):
        candidates, styles = [], {}
        for hwnd in self.desktop.windows(os.getpid()):
            style = gui.GetWindowLong(hwnd, C.GWL_EXSTYLE)
            owner = gui.GetWindow(hwnd, C.GW_OWNER)
            styles[hwnd] = [gui.GetClassName(hwnd), hex(style), owner]
            app = style & C.WS_EX_APPWINDOW or not (owner or style & C.WS_EX_NOACTIVATE)
            if app and not style & C.WS_EX_TOOLWINDOW:
                candidates.append(hwnd)
        main = wrapper(self.root)
        required = C.WS_EX_NOACTIVATE | C.WS_EX_APPWINDOW
        if gui.GetWindowLong(main, C.GWL_EXSTYLE) & required != required:
            self.failures.append(label + " main styles")
        for layer in (self.overlay.subtitle_view._layer, self.overlay.subtitle_view._hit_layer):
            if layer.window and layer.window.winfo_ismapped():
                h = wrapper(layer.window)
                assert gui.GetWindow(h, C.GW_OWNER) == main
                assert gui.GetWindowLong(h, C.GWL_EXSTYLE) & C.WS_EX_NOACTIVATE
        if candidates != [main]:
            self.failures.append(label + " taskbar candidates")
        print(json.dumps(dict(phase=label, main=main, exstyle_owner=styles, candidates=candidates)))

    def focus(self):
        if self.slide not in self.desktop.windows(self.pid):
            raise RuntimeError("Synthetic slide is no longer visible.")
        info = GuiThread(ctypes.sizeof(GuiThread))
        if not ctypes.windll.user32.GetGUIThreadInfo(proc.GetWindowThreadProcessId(self.slide)[0], ctypes.byref(info)):
            raise ctypes.WinError()
        order = list(map(int, self.desktop.handle.EnumDesktopWindows()))
        assert order.index(wrapper(self.root)) < order.index(self.slide)
        return gui.GetForegroundWindow() or None, info.active, info.focus

    def navigate(self, key, expected):
        before = self.focus()
        row = dict(key=key, before=before)
        if before != self.initial:
            self.failures.append("navigation target")
            return
        # Only send to the verified synthetic keyboard target on this desktop.
        gui.PostMessage(before[2], C.WM_KEYDOWN, key, 1)
        gui.PostMessage(before[2], C.WM_KEYUP, key, 0xc0000001)
        for _ in range(50):
            self.root.update()
            if self.focus() != before:
                raise AssertionError("Slide focus changed during navigation.")
            if self.page() == expected:
                print(json.dumps(dict(**row, after=self.focus(), page=expected)))
                return
            time.sleep(.025)
        raise AssertionError("Slide did not advance.")

    def gesture(self, label, widget, *, dx=0, dy=0, double=False, edge=False):
        self.timestamp += 1000
        before = self.focus()
        clicks = []
        for seq in range(2 if double else 1):
            h = widget.winfo_id()
            owner = wrapper(widget)
            assert owner in self.desktop.windows(os.getpid())
            # Deliver the real WM_MOUSEACTIVATE query separately from Tk's
            # synthetic pointer events. Never move or inject the user's mouse.
            response = gui.SendMessage(h, C.WM_MOUSEACTIVATE, owner, (C.WM_LBUTTONDOWN << 16) | C.HTCLIENT)
            clicks.append(response)
            if response != C.MA_NOACTIVATE:
                self.failures.append(label + " WM_MOUSEACTIVATE")
            x = widget.winfo_width() - 2 if edge else widget.winfo_width() // 2
            y = widget.winfo_height() // 2
            stamp = self.timestamp + seq * 100
            widget.event_generate("<ButtonPress-1>", x=x, y=y, time=stamp)
            self.root.update()
            if self.focus() != before:
                self.failures.append(label + " press")
            if dx or dy:
                widget.event_generate("<B1-Motion>", x=x+dx, y=y+dy, time=stamp+15)
                self.root.update()
                if self.focus() != before:
                    self.failures.append(label + " motion")
            widget.event_generate("<ButtonRelease-1>", x=x, y=y, time=stamp+30)
            self.root.update()
        after = self.focus()
        print(json.dumps(dict(gesture=label, before=before, after=after, replies=clicks,
                              explicit_activations=len(self.activations))))
        if self.activations or before != after:
            self.failures.append(label + " activation")
        self.activations.clear()

    def exercise(self, pid, slide, page):
        self.pid, self.slide, self.page = pid, slide, page
        r, o = self.root, self.overlay
        self.initial = self.focus()
        assert self.initial[0] in (None, slide) and self.initial[1] == slide
        assert gui.GetAncestor(self.initial[2], C.GA_ROOT) == slide
        bounds = gui.GetWindowRect(slide)
        print(json.dumps(dict(slide=slide, bounds=bounds, initial=self.initial)))
        assert bounds == (0, 0, r.winfo_screenwidth(), r.winfo_screenheight())
        assert self.page() == 1
        self.shell("mapped")
        self.gesture("caption", o.subtitle_view._layer.window)
        self.gesture("background", o.subtitle_view.canvas)
        self.navigate(C.VK_RIGHT, 2)
        # Exercise drag/resize and a slide change during a real overlay
        # prefix, then complete the same caption with the toolbar hidden.
        prefix = "本页已经讲完，"
        example = "Страница закончена, перейдём к следующей."
        streaming = hasattr(self.state, "show_clause")
        if streaming:
            self.state.confirm_source(2, example)
            self.state.show_clause(2, prefix, 3.)
            o.render()
            r.update()
            assert o.subtitle_view.page_text == prefix and self.focus() == self.initial
            self.shell("first clause")
        x, y = r.winfo_x(), r.winfo_y()
        self.gesture("drag", o.subtitle_view._layer.window, dx=25, dy=12)
        assert (r.winfo_x(), r.winfo_y()) == (x+25, y+12)
        width = r.winfo_width()
        self.gesture("resize", o.content, dx=30, edge=True)
        assert r.winfo_width() == width+30
        self.navigate(C.VK_NEXT, 3)
        self.gesture("hide", o.subtitle_view.canvas, double=True)
        assert not self.state.toolbar_visible
        if streaming:
            full = prefix + "继续看下一页。"
            self.state.add_subtitle(SubtitleEntry(2, example, full, 4., .1, .7))
            assert self.state.reading.advance(4.).index == 2
            o.render()
            r.update()
            assert o.subtitle_view.page_text == full and self.focus() == self.initial
            assert not o.subtitle_view.chinese_overflow
            self.shell("completed clause")
        self.gesture("show", o.subtitle_view.canvas, double=True)
        assert self.state.toolbar_visible
        view = o.subtitle_view
        if hasattr(view, "growing"):
            # Turn a real slide between the first and second portions of a
            # fully translated cue. No keyboard focus may leave the show.
            self.state.chinese_font_size = 18
            first = "先把这一组数据记在黑板上，"
            complete = first + "再把测量结果与前面的记录作比较。"
            self.state.add_subtitle(SubtitleEntry(3, "Сравним результаты.", complete, 9., .1, .7))
            assert self.state.reading.advance(9.).index == 3
            o.render()
            r.update()
            assert view.growing and view.page_text == first and self.focus() == self.initial
            origin = view._rows[1]
            self.shell("paced opening")
        self.navigate(C.VK_LEFT, 2)
        if hasattr(view, "growing"):
            view.complete_page()
            r.update()
            assert view.page_text == complete and not view.chinese_overflow
            assert view._rows[1] == origin and self.focus() == self.initial
            self.shell("paced completion")
        self.gesture("start", o.start_stop_button)
        assert self.starts == [True]
        o.set_opacity(0.)
        r.update()
        self.shell("transparent")
        self.gesture("hit", o.subtitle_view._hit_layer.window, dx=12)
        assert r.winfo_x() == x+37
        self.navigate(C.VK_PRIOR, 1)
        self.frame()
        self.navigate(C.VK_RIGHT, 2)

    def frame(self):
        r, o = self.root, self.overlay
        o.set_opacity(.88)
        o.toggle_borderless()
        r.update()
        self.shell("framed")
        hwnd = wrapper(r)
        for hit in (C.HTCAPTION, C.HTRIGHT, C.HTTOPLEFT, C.HTBOTTOMRIGHT):
            response = gui.SendMessage(hwnd, C.WM_MOUSEACTIVATE, hwnd, (C.WM_NCLBUTTONDOWN << 16) | hit)
            if response != C.MA_NOACTIVATE:
                self.failures.append("frame activation")
                continue  # Never enter the native modal loop on the private desktop.
            before = self.focus()
            x, y, right, bottom = gui.GetWindowRect(hwnd)
            center = (x + right)//2, (y + bottom)//2
            px, py = {
                C.HTCAPTION: (center[0], y+16), C.HTRIGHT: (right-2, center[1]),
                C.HTTOPLEFT: (x+2, y+2), C.HTBOTTOMRIGHT: (right-2, bottom-2),
            }[hit]
            cx, cy = gui.ScreenToClient(hwnd, (px+20, py+10))
            end = win32api.MAKELONG(cx & 0xffff, cy & 0xffff)
            gui.PostMessage(hwnd, C.WM_NCLBUTTONDOWN, hit, win32api.MAKELONG(px, py))
            r.update()
            assert self.focus() == before and gui.GetCapture() == hwnd
            gui.PostMessage(hwnd, C.WM_MOUSEMOVE, C.MK_LBUTTON, end)
            r.update()
            assert self.focus() == before
            gui.PostMessage(hwnd, C.WM_LBUTTONUP, 0, end)
            r.update()
            expected = {
                C.HTCAPTION: (x+20, y+10, right+20, bottom+10), C.HTRIGHT: (x, y, right+20, bottom),
                C.HTTOPLEFT: (x+20, y+10, right, bottom), C.HTBOTTOMRIGHT: (x, y, right+20, bottom+10),
            }[hit]
            after = self.focus()
            print(json.dumps(dict(frame=hit, reply=response, before=before, after=after)))
            assert gui.GetWindowRect(hwnd) == expected and before == after == self.initial
        o.toggle_borderless()
        r.update()
        o.set_opacity(0.)
        r.update()

    def settings_minimize(self):
        o, r = self.overlay, self.root
        panel = o.settings_panel
        panel.select_page("Diagnostics")
        o.set_running(True)
        r.update()
        hwnd = wrapper(panel.window)
        info = TitleBarInfo(ctypes.sizeof(TitleBarInfo))
        gui.SendMessage(hwnd, 0x033F, 0, ctypes.addressof(info))  # WM_GETTITLEBARINFOEX
        for index in (2, 5):  # Minimize, Close
            button = info.buttons[index]
            assert not info.states[index] & 0x8001  # INVISIBLE | UNAVAILABLE
            assert button.right > button.left and button.bottom > button.top
        position = gui.GetWindowRect(hwnd)
        gui.PostMessage(hwnd, C.WM_SYSCOMMAND, C.SC_MINIMIZE, 0)
        r.update()
        assert not gui.IsWindowVisible(hwnd) and panel.minimized and not self.state.settings_visible
        assert not gui.IsIconic(wrapper(r)) and o.running
        self.state.add_subtitle(SubtitleEntry(4, "Дальше.", "继续。", 16., .1, .7))
        self.state.reading.advance(16.)
        o.render()
        r.update()
        assert o.subtitle_view.page_text == "继续。" and not panel.is_visible()
        self.shell("settings minimized")
        gui.SetActiveWindow(wrapper(r))
        r.update()
        assert panel.is_visible() and panel.nav.active == "Diagnostics"
        assert gui.GetWindowRect(hwnd) == position and not panel.minimized
        self.shell("settings restored")
        gui.PostMessage(hwnd, C.WM_CLOSE, 0, 0)
        r.update()
        assert not panel.is_visible() and not panel.minimized and o.running
        assert not self.stops and not self.exits and self.starts == [True]
        o.toggle_settings_panel()
        r.update()
        assert wrapper(panel.window) == hwnd and panel.is_visible()
        o.set_running(False)

    def recovery(self):
        o, r = self.overlay, self.root
        o.hide_settings_panel()
        target = o.subtitle_view._hit_layer.window
        target.event_generate("<ButtonPress-3>", x=20, y=20)
        target.event_generate("<ButtonRelease-3>", x=20, y=20)
        r.update()
        assert o.settings_panel.is_visible()
        panel = wrapper(o.settings_panel.window)
        assert gui.SendMessage(panel, C.WM_MOUSEACTIVATE, panel, (C.WM_LBUTTONDOWN << 16) | C.HTCLIENT) == C.MA_ACTIVATE
        gui.SetActiveWindow(panel)
        r.update()
        assert gui.GetActiveWindow() == panel and gui.GetAncestor(gui.GetFocus(), C.GA_ROOT) == panel
        self.shell("settings")
        if hasattr(o.settings_panel, "minimized"):
            self.settings_minimize()
        else:
            self.failures.append("settings minimize unavailable")
        for _ in range(2):
            old = wrapper(r)
            o.toggle_borderless()
            r.update()
            assert old != wrapper(r)
            self.shell("decoration")
            for w in (r, o.subtitle_view._layer.window, o.subtitle_view._hit_layer.window):
                if gui.SendMessage(w.winfo_id(), C.WM_MOUSEACTIVATE, wrapper(w),
                                   (C.WM_LBUTTONDOWN << 16) | C.HTCLIENT) != C.MA_NOACTIVATE:
                    self.failures.append("recreated wrapper")
        o.hide_settings_panel()
        r.update()
        gui.PostMessage(wrapper(r), C.WM_SYSCOMMAND, C.SC_MINIMIZE, 0)
        r.update()
        assert gui.IsIconic(wrapper(r))
        gui.PostMessage(wrapper(r), C.WM_SYSCOMMAND, C.SC_RESTORE, 0)
        r.update()
        assert not gui.IsIconic(wrapper(r)) and o.settings_panel.is_visible()
        self.shell("restored")
        o.hide_settings_panel()
        gui.PostMessage(wrapper(r), C.WM_SYSCOMMAND, C.SC_MINIMIZE, 0)
        r.update()
        assert gui.IsIconic(wrapper(r))
        check_relaunch(self.desktop, o)
        self.shell("relaunch")
        assert not self.errors, self.errors


def main():
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("--powerpoint", action="store_true")
    args.add_argument("--baseline", action="store_true")
    options = args.parse_args()
    if not __debug__:
        raise RuntimeError("Run with assertions enabled.")
    desktop = Desktop()
    scratch = Path(__file__).resolve().parents[1] / ".codex-tmp/overlay-probes" / desktop.name
    scratch.mkdir(parents=True)
    for name in ("LOCALAPPDATA", "APPDATA", "TMP", "TEMP"):
        os.environ[name] = str(scratch)
    configure_dpi()
    print(json.dumps(dict(version=__version__, powerpoint=options.powerpoint)))
    probe = Probe(desktop)
    root = probe.root
    try:
        if options.powerpoint:
            from synthetic_slideshow import powerpoint, slide_number
            with powerpoint(desktop, scratch) as (pid, slide):
                probe.exercise(pid, slide, lambda: slide_number(slide))
        else:
            standin = tk.Toplevel(root)
            standin.overrideredirect(True)
            standin.geometry(f"{root.winfo_screenwidth()}x{root.winfo_screenheight()}+0+0")
            page = tk.IntVar(value=1)
            for event, delta in (("Right", 1), ("Next", 1), ("Left", -1), ("Prior", -1)):
                standin.bind(f"<{event}>", lambda _, d=delta: page.set(page.get()+d))
            root.update()
            gui.SetActiveWindow(wrapper(standin))
            root.update()
            probe.exercise(os.getpid(), wrapper(standin), page.get)
            standin.destroy()
        probe.recovery()
        print(json.dumps(dict(failures=probe.failures, baseline=options.baseline)))
        if probe.failures and not options.baseline:
            raise SystemExit(1)
    finally:
        root.destroy()


if __name__ == "__main__":
    main()
