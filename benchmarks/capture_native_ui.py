"""Capture the live Rust controls and caption windows on a private Windows desktop.

Run with pywin32, psutil and Pillow. Only the windows created by this run
are printed. Live mode stays idle. The built-in demo supplies all speech.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import ctypes
import json
import math
from pathlib import Path
import time
from types import SimpleNamespace

import win32con as c
import win32gui as gui
import win32process

from verify_native_windows import Probe, fingerprint, user, wait

PAGES = ("02 字幕样式", "03 麦克风", "04 识别与翻译", "05 文件与诊断", "06 快捷键")
SCALE = 1.5
WIDTH, HEIGHT = 1638, 1113
GAP = 24


@contextmanager
def bitmap(hwnd, width, height):
    import win32ui  # Load MFC only after entering the isolated desktop.

    dc = gui.GetDC(hwnd)
    source = win32ui.CreateDCFromHandle(dc)
    memory = source.CreateCompatibleDC()
    bmp = win32ui.CreateBitmap()
    bmp.CreateCompatibleBitmap(source, width, height)
    old = memory.SelectObject(bmp)
    try:
        yield memory, bmp
    finally:
        memory.SelectObject(old)
        gui.DeleteObject(bmp.GetHandle())
        memory.DeleteDC()
        source.DeleteDC()
        gui.ReleaseDC(hwnd, dc)


def frame_pixels(bmp, layer: Path | None = None, corners: bytes = b""):
    from PIL import Image

    info = bmp.GetInfo()
    size = (info["bmWidth"], info["bmHeight"])
    pixels = bmp.GetBitmapBits(True)
    if info["bmBitsPixel"] != 32 or len(set(pixels[::17])) < 6:
        raise RuntimeError(f"Empty or unsupported print surface of size {size}")
    if layer:
        # Windows flattens a layered HWND against black. Only accept native
        # alpha when the original premultiplied pixels match the live print.
        raw = layer.read_bytes()
        if (len(raw) != len(pixels)
                or any(raw[c::4] != pixels[c::4] for c in range(3))):
            raise RuntimeError(f"Caption frame does not match the Windows print for {layer.name}")
        return Image.frombytes("RGBA", size, raw, "raw", "BGRa")
    if corners:
        # PrintWindow exposes premultiplied BGR, but fills A with 255.
        # Retrieve the exact outer alpha from the native renderer test.
        w, h = size
        r = math.isqrt(len(corners))
        if r*r != len(corners) or size != (WIDTH, HEIGHT) or corners[0] != 0:
            raise RuntimeError("Invalid main window coverage")
        raw = bytearray(pixels)
        for y in range(r):
            for x in range(r):
                a = corners[y*r+x]
                for i in (y*w+x, y*w+w-1-x, (h-1-y)*w+x, (h-y)*w-1-x):
                    if max(raw[4*i:4*i+3]) > a:
                        raise RuntimeError("The printed window and the native corner mask differ")
                    raw[4*i+3] = a
        return Image.frombytes("RGBA", size, bytes(raw), "raw", "BGRa")
    return Image.frombytes("RGB", size, pixels, "raw", "BGRX")


def save(image, path: Path):
    path.parent.mkdir(exist_ok=True, parents=True)
    with path.open("xb") as file:
        image.save(file, "PNG", compress_level=4)


class Gallery:
    def __init__(self, exe: Path, home: Path, output: Path, work: Path,
                 layers: Path | None = None):
        self.output = output
        self.layers = layers
        self.probe = Probe(SimpleNamespace(exe=exe, home=home, work=work, lang="zh", wav=None,
                                          bilingual=True, cancel=False))
        self.probe.env["RU_ZH_UI_DPI"] = str(round(96 * SCALE))
        self.probe.env["RU_ZH_SUBTITLES"] = str(self.probe.root / "subtitles")

    def layer(self, name: str):
        return self.layers / f"{name}.bgra" if self.layers else None

    @contextmanager
    def session(self, *, demo=False, opacity=.88):
        p = self.probe
        # Seed only the isolated profile, never read the user's saved sessions.
        prefs = {"version": 1, "preferences": {
            "auto_start": False, "ui_language": "zh",
            "main_rect": [24, 12, WIDTH, HEIGHT],
            "window_rect": [24, 12 + HEIGHT + GAP, WIDTH, 0],
            "show_russian": True, "text_outline": True, "opacity": opacity,
        }}
        (p.root / "preferences.json").write_text(json.dumps(prefs), encoding="utf-8")
        p.options = ["overlay-demo" if demo else "live-overlay", "--duration", "0",
                     "--no-auto-start", "--language", "zh", "--srt-dir", "subtitles"]
        p.main = p.caption = 0
        p.handle, _, p.pid, _ = p.launch()
        try:
            p.main = wait(lambda: next((h for n, h in p.windows().items()
                                        if n.startswith("RuZh.Native.Main.")), None))
            p.caption = wait(lambda: p.windows().get("RuZh.Native.Caption"))
            wait(lambda: gui.IsWindowVisible(p.main) and gui.IsWindowVisible(p.caption))
            cw, ch = gui.GetClientRect(p.main)[2:]
            x0, y0, x1, y1 = gui.GetWindowRect(p.main)
            gui.SetWindowPos(p.main, 0, 24, 12, x1 - x0 + WIDTH - cw, y1 - y0 + HEIGHT - ch,
                             c.SWP_NOZORDER | c.SWP_NOACTIVATE)
            wait(lambda: gui.GetClientRect(p.main)[2:] == (WIDTH, HEIGHT))
            time.sleep(.45)
            yield
        finally:
            p.close()

    def click(self, x, y):
        hwnd = self.probe.main
        point = (round(y * SCALE) << 16) | round(x * SCALE)
        for event, button in ((c.WM_MOUSEMOVE, 0), (c.WM_LBUTTONDOWN, 1), (c.WM_LBUTTONUP, 0)):
            gui.SendMessage(hwnd, event, button, point)
        gui.SendMessage(hwnd, 0x02a3, 0, 0)  # WM_MOUSELEAVE: no accidental hover.
        time.sleep(.08)

    def language(self, code):
        labels = {"zh": "俄中实时字幕", "ru": "Живые субтитры", "en": "Live Subtitles"}
        label = gui.GetWindowText(self.probe.main)
        width = 176 if label == labels["zh"] else 216
        y = HEIGHT / SCALE - 108
        part = ("zh", "en", "ru").index(code)
        self.click(20 + (width - 24) * (part + .5) / 3, y)
        wait(lambda: gui.GetWindowText(self.probe.main) == labels[code])

    def frame(self, hwnd, layer=None):
        if win32process.GetWindowThreadProcessId(hwnd)[1] != self.probe.pid:
            raise RuntimeError("Unexpected window owner")
        w, h = gui.GetClientRect(hwnd)[2:]
        with bitmap(hwnd, w, h) as (dc, bmp):
            if not user.PrintWindow(hwnd, dc.GetSafeHdc(), 3):
                raise ctypes.WinError(ctypes.get_last_error())
            corners = b""
            if self.layers and hwnd == self.probe.main:
                corners = (self.layers / "corner.a8").read_bytes()
            return frame_pixels(bmp, layer, corners)

    def page(self, path: Path):
        save(self.frame(self.probe.main), path)

    def controls(self):
        with self.session():
            fingerprints = set()
            for n, page in enumerate(PAGES):
                if n:
                    self.click(36, 92 + 48 * n)
                frame = self.frame(self.probe.main)
                fingerprints.add(hash(frame.tobytes()))
                save(frame, self.output / (page + ".png"))
            if len(fingerprints) != len(PAGES):
                raise RuntimeError("One or more control pages did not open")
            self.click(36, 92)
            for code, name in (("ru", "07 Русский"), ("en", "08 English")):
                self.language(code)
                self.page(self.output / (name + ".png"))

    def playback(self):
        from PIL import Image
        p = self.probe
        target = self.output
        with self.session(demo=True):
            idle = fingerprint(p.caption)
            p.key(c.VK_F8)
            wait(lambda: fingerprint(p.caption) != idle)
            time.sleep(.25)
            caption = self.frame(p.caption, self.layer("dual"))
            save(caption, target / "09 俄中双语.png")
            main = self.frame(p.main)
            w = max(main.width, caption.width) + 2 * GAP
            h = main.height + caption.height + 3 * GAP
            both = Image.new("RGBA", (w, h), (210, 214, 220, 255))
            both.alpha_composite(main.convert("RGBA"), ((w-main.width)//2, GAP))
            both.alpha_composite(caption.convert("RGBA"), ((w-caption.width)//2, main.height+2*GAP))
            save(both.convert("RGB"), target / "01 运行中 · 双窗口.png")
            old_height = gui.GetClientRect(p.caption)[3]
            self.click(250, 146)
            self.click(250, 215)
            wait(lambda: gui.GetClientRect(p.caption)[3] < old_height * .6)
            save(self.frame(p.caption, self.layer("mono")), target / "10 中文单行.png")
        with self.session(demo=True, opacity=0):
            save(self.frame(p.caption, self.layer("waiting")), target / "11 透明背景等待语音.png")

    def run(self):
        self.output.mkdir(parents=True)
        self.controls()
        self.playback()
        print(f"{len(list(self.output.rglob('*.png')))} PNG files saved in {self.output}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for opt in ("exe", "home", "work", "out"):
        parser.add_argument("--" + opt, type=Path, required=True)
    parser.add_argument("--layers", type=Path, help="Native 144-DPI coverage and built-in caption layers from the UI tests")
    args = parser.parse_args()
    user.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    Gallery(args.exe, args.home, args.out, args.work, args.layers).run()
