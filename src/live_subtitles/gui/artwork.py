"""Small, resolution-independent artwork for Tk and the Windows executable.

All coordinates in the glyph set are on a 24-unit grid. Evaluate coverage at
the final device resolution. Only tiny static control images use NumPy here,
never the real-time text surface or the frame timer.
"""
from __future__ import annotations

from functools import lru_cache
import struct
import zlib

import numpy as np


def _rgb(color: str) -> np.ndarray:
    return np.array(list(bytes.fromhex(color.lstrip("#"))), dtype=np.float32)


def _chunk(name: bytes, data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + name + data + struct.pack(">I", zlib.crc32(name + data))


def _png(pixels: np.ndarray) -> bytes:
    h, w, channels = pixels.shape
    header = struct.pack(">2I5B", w, h, 8, 6, 0, 0, 0)
    lines = np.zeros((h, 1 + w * channels), dtype=np.uint8)
    lines[:, 1:] = pixels.reshape(h, -1)
    return (b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", header)
            + _chunk(b"IDAT", zlib.compress(lines.tobytes(), 2)) + _chunk(b"IEND", b""))


class _Drawing:
    """Signed distance shapes with antialiasing and premultiplied compositing."""

    def __init__(self, w, h, units):
        self.x = (np.arange(w, dtype=np.float32)[None, :] + 0.5) * units / h
        self.y = (np.arange(h, dtype=np.float32)[:, None] + 0.5) * units / h
        self.scale = h / units
        self.buffer = np.zeros((h, w, 4), dtype=np.float32)

    def box(self, left, top, right, bottom, radius):
        dx = np.abs(self.x - (left + right) / 2) - (right - left) / 2 + radius
        dy = np.abs(self.y - (top + bottom) / 2) - (bottom - top) / 2 + radius
        return (np.hypot(np.maximum(dx, 0), np.maximum(dy, 0))
                + np.minimum(np.maximum(dx, dy), 0) - radius)

    def circle(self, x, y, radius):
        return np.hypot(self.x - x, self.y - y) - radius

    def path(self, *points, thickness=1.85):
        distance = np.inf
        for (x, y), (end_x, end_y) in zip(points, points[1:]):
            dx, dy = end_x - x, end_y - y
            t = np.clip(((self.x - x) * dx + (self.y - y) * dy) / (dx * dx + dy * dy), 0, 1)
            distance = np.minimum(distance, np.hypot(self.x - x - t * dx, self.y - y - t * dy))
        return distance - thickness / 2

    def paint(self, distance, color, opacity=1.0):
        if isinstance(color, str):
            color = _rgb(color)
        alpha = (np.clip(0.5 - self.scale * distance, 0, 1) * opacity)[..., None]
        self.buffer *= 1 - alpha
        self.buffer[:, :, :3] += color * alpha
        self.buffer[:, :, 3:] += 255 * alpha

    def gradient(self, start, end, amount):
        return _rgb(start) + np.clip(amount, 0, 1)[..., None] * (_rgb(end) - _rgb(start))

    def png(self):
        pixels = self.buffer
        pixels[:, :, :3] *= 255 / np.maximum(1, pixels[:, :, 3:])
        return _png(np.rint(np.clip(pixels, 0, 255)).astype(np.uint8))


def _glyph(d, name):
    x, y = d.x, d.y
    path, box, circle = d.path, d.box, d.circle

    def stroke(shape):
        return np.abs(shape) - 0.94

    combined = np.minimum.reduce
    if name == "captions":
        return combined([stroke(box(2, 4, 22, 20, 3.4)), path((6, 10), (18, 10)),
                         path((6, 14.3), (12, 14.3)), path((15.5, 14.3), (18, 14.3))])
    if name == "mic":
        return combined([stroke(box(8.4, 2, 15.6, 14, 3.6)),
                         np.maximum(stroke(circle(12, 10.3, 7.4)), 10 - y),
                         path((12, 18), (12, 22)), path((9, 22), (15, 22))])
    if name == "window":
        return combined([stroke(box(2, 4, 22, 20, 3.5)), path((2.5, 9), (21.5, 9)),
                         box(11, 12, 19, 17, 1.5)])
    if name == "activity":
        return combined([stroke(circle(12, 12, 9.8)),
                         path((5.7, 12), (8.6, 12), (10.6, 7.3), (13.5, 16.7),
                              (15.6, 12), (18.4, 12), thickness=1.7)])
    if name == "history":
        return combined([np.maximum(stroke(circle(12.2, 12.2, 9)), np.minimum(4 - x, y - 9)),
                         path((2.5, 4.4), (2.5, 9.4), (7.5, 9.4)),
                         path((12, 7), (12, 12.6), (15.8, 15))])
    if name == "settings":
        angle = np.arctan2(y - 12, x - 12)
        radius = 8.25 + np.clip(1.7 * np.cos(angle * 8), -1.0, 1.0)
        return np.minimum(stroke(circle(12, 12, radius)), stroke(circle(12, 12, 3.2)))
    if name == "more":
        return combined([circle(i, 12, 1.8) for i in (4.6, 12, 19.4)])
    if name == "pin":
        return combined([path((10, 3.4), (20.6, 14)), path((12, 5.4), (7.2, 9.1),
                         (3.6, 9.1), (14.9, 20.4), (14.9, 16.8), (18.6, 12)),
                         path((9, 15), (3, 21))])
    if name == "play":
        return np.maximum(6 - x, (x - 20 + 1.65 * np.abs(y - 12)) / 1.93) - 0.8
    if name == "pause":
        return np.minimum(box(5, 4, 10, 20, 1.6), box(14, 4, 19, 20, 1.6))
    if name == "stop":
        return box(4, 4, 20, 20, 3.4)
    if name == "close":
        return np.minimum(path((6, 6), (18, 18), thickness=2.4), path((6, 18), (18, 6), thickness=2.4))
    if name == "refresh":
        return combined([np.maximum(stroke(circle(12, 12, 8.3)), np.minimum(x - 15, 11 - y)),
                         path((20, 3.5), (20, 8.5), (15, 8.5))])
    if name == "folder":
        return combined([stroke(box(2, 7, 22, 20, 2.5)), path((2, 10), (2, 6), (3.6, 4.5),
                         (9, 4.5), (11.5, 7)), path((2.7, 11), (21.3, 11))])
    if name == "check":
        return path((4.8, 12.6), (9.6, 17.5), (19.8, 6.6), thickness=2.75)
    if name == "keyboard":
        return combined([stroke(box(1.5, 5, 22.5, 19, 3)), path((8, 15.6), (16, 15.6))]
                        + [circle(i, j, 1) for i in (5.5, 9.8, 14.2, 18.5) for j in (9, 12.3)])
    if name == "copy":
        return combined([stroke(box(8, 8, 21, 21.5, 2.8)), path((4.8, 16), (3, 14.4), (3, 5),
                         (5.2, 2.7), (14.4, 2.7), (16, 4.5))])
    if name == "search":
        return np.minimum(stroke(circle(10.2, 10.2, 7.2)), path((15.5, 15.5), (21, 21), thickness=2.4))
    if name == "globe":
        return combined([stroke(circle(12, 12, 9.5)), path((3, 12), (21, 12)),
                         stroke(np.hypot((x - 12) * 2.25, y - 12) - 9.5) - 0.5])
    if name == "alert":
        return combined([stroke(circle(12, 12, 9.5)), path((12, 7), (12, 13), thickness=2.3),
                         circle(12, 16.6, 1.3)])
    if name in ("up", "down"):
        cy = 8 if name == "up" else 16
        return combined([path((5, 12), (12, cy), (19, 12)),
                         path((12, cy), (12, 24 - cy)), path((4, cy * 2 - 12), (20, cy * 2 - 12))])
    if name == "chevrons":
        return np.minimum(path((7, 9), (12, 4), (17, 9)), path((7, 15), (12, 20), (17, 15)))
    if name == "forward":
        return path((9, 5.5), (15.5, 12), (9, 18.5), thickness=2.1)
    raise ValueError(f"Unknown control glyph: {name}")


@lru_cache(maxsize=160)
def symbol(name: str, size: int, color: str, tile: str = "") -> bytes:
    d = _Drawing(size, size, 24)
    if tile:
        shape = d.box(0, 0, 24, 24, 5.6)
        d.paint(shape, d.gradient(tile, "#ffffff", 0.24 * (1 - d.y / 24)))
        d.paint(np.abs(shape + 0.45) - 0.45, "#ffffff", 0.16)
        d.x, d.y = (d.x - 12) * 1.38 + 12, (d.y - 12) * 1.38 + 12
        d.scale /= 1.38
    d.paint(_glyph(d, name), color)
    return d.png()


@lru_cache(maxsize=10)
def app_icon(size: int) -> bytes:
    """A speech bubble with five voice bars, also used by the installer."""
    d = _Drawing(size, size, 64)
    x, y = d.x, d.y
    edge = d.box(1, 1, 63, 63, 15.5)
    d.paint(edge, d.gradient("#31caff", "#3740dc", (y * 0.85 + x * 0.32) / 64))
    d.paint(np.maximum(edge, d.circle(67, 45, 36)), "#8053ff", 0.32)
    d.paint(np.abs(edge + 0.6) - 0.6, "#ffffff", 0.28)
    bubble = d.box(9, 12, 55, 47, 11)
    tail = np.maximum(np.maximum(19 - x, y - 54 + 0.63 * (x - 19)), 44 - y)
    shape = np.minimum(bubble, tail)
    d.paint(shape - 0.9, "#103a98", 0.22)
    d.paint(shape, d.gradient("#ffffff", "#deefff", (y - 17) / 40))
    for i, h in enumerate((8, 15, 23, 13, 7)):
        cx = 18.5 + i * 6.75
        d.paint(d.box(cx - 2.05, 29.5 - h / 2, cx + 2.05, 29.5 + h / 2, 2.05),
                d.gradient("#1883f6", "#5943e6", (x - 15) / 40))
    return d.png()


@lru_cache(maxsize=128)
def plate(size: int, radius: int, color: str, border: str = "", base: str = "") -> bytes:
    """Nine-slice background with real alpha around each corner."""
    d = _Drawing(size, size, size)
    shape = d.box(0, 0, size, size, radius)
    if base:
        d.paint(-1 + 0 * shape, base)
    if color:
        d.paint(shape, color)
    if border:
        d.paint(np.abs(shape + 0.5) - 0.5, border)
    return d.png()


def thumb(size: int, focus: bool = False) -> bytes:
    d = _Drawing(size, size, 24)
    if focus:
        d.paint(d.circle(12, 12, 11.6), "#72b6ff")
    d.paint(d.circle(12, 13, 9.8), "#070710", 0.35)
    d.paint(d.circle(12, 12, 9), "#ffffff")
    return d.png()


def switch(height: int, position: float, tone: str, focus: bool = False) -> bytes:
    d = _Drawing(round(height * 1.6), height, 30)
    if focus:
        d.paint(np.abs(d.box(1, 1, 47, 29, 14)) - 1, "#82bcff")
    d.paint(d.box(4, 4, 44, 26, 11), tone)
    x = 15 + 18 * position
    d.paint(d.circle(x, 15.7, 9.7), "#090915", 0.3)
    d.paint(d.circle(x, 15, 9.1), "#ffffff")
    return d.png()


def swatch(size: int, color: str, selected: bool) -> bytes:
    d = _Drawing(size, size, 28)
    if selected:
        d.paint(np.abs(d.circle(14, 14, 12.8)) - 1, "#84c2ff")
    disk = d.circle(14, 14, 9 if selected else 10.4)
    if color:
        d.paint(disk, color)
    else:
        # The original text palette uses separate source and translation colors.
        d.paint(disk, "#ffffff")
        d.paint(np.maximum(disk, d.x + d.y - 28), "#b4bac9")
    d.paint(np.abs(disk + 0.5) - 0.5, "#ffffff", 0.35)
    return d.png()


def waveform(height: int) -> bytes:
    """An idle illustration. It never represents a microphone level."""
    d = _Drawing(round(height * 4), height, 40)
    heights = (3, 4, 9, 13, 7, 5, 11, 22, 12, 18, 32, 15, 9, 23, 37,
               25, 12, 17, 31, 17, 8, 13, 21, 10, 6, 11, 8, 4, 3)
    gradient = d.gradient("#39dddb", "#438aff", d.x / 77)
    gradient += np.clip((d.x - 77) / 75, 0, 1)[..., None] * (_rgb("#bb85ff") - _rgb("#438aff"))
    for i, length in enumerate(heights):
        cx = 80 + (i - 14) * 5.4
        d.paint(d.box(cx - 1.65, 20 - length / 2, cx + 1.65, 20 + length / 2, 1.6),
                gradient, min(1, 0.42 + min(i, 28 - i) * 0.11))
    return d.png()


def preparation(height: int, stage: int) -> bytes:
    """Three real loading stages, with no simulated percentage or spinner."""
    d = _Drawing(round(height * 12), height, 12)
    for i in range(3):
        left = 2 + i * 48
        d.paint(d.box(left, 4, left + 44, 8, 2),
                ("#47d7c9", "#529bff", "#b28fff")[i] if i <= stage else "#3a3e48")
    return d.png()
