"""Per-monitor full-resolution Direct2D surfaces for the Python desktop."""
from __future__ import annotations

from contextlib import ExitStack, contextmanager
import ctypes as ct
from ctypes import wintypes as wt
import math
from typing import Any, NamedTuple

from .caption_bitmap import _BitmapHeader, _Blend
from .directwrite import (F, I, P, U, Factory, Font, Fonts, Geometry, Interface,
                          Line, Matrix, Point, Sink, check, iid, method, ref, trace)
from .win32 import bind, load_library


class Rect(NamedTuple):
    x: float
    y: float
    w: float
    h: float

    @property
    def cx(self) -> float:
        return self.x + self.w / 2

    @property
    def cy(self) -> float:
        return self.y + self.h / 2

    @property
    def right(self) -> float:
        return self.x + self.w

    @property
    def bottom(self) -> float:
        return self.y + self.h

    def contains(self, x: float, y: float) -> bool:
        return self.x <= x < self.right and self.y <= y < self.bottom

    def inset(self, margin: float) -> Rect:
        return Rect(self.x + margin, self.y + margin, self.w - 2 * margin, self.h - 2 * margin)


class _Props(ct.Structure):
    _fields_ = [("kind", U), ("format", U), ("alpha", U), ("dx", F), ("dy", F),
                ("usage", U), ("level", U)]


class _Stroke(ct.Structure):
    _fields_ = [("start", U), ("end", U), ("dash", U), ("join", U),
                ("miter", F), ("style", U), ("offset", F)]


class _Layer(ct.Structure):
    _fields_ = [("bounds", F * 4), ("mask", P), ("aa", U), ("transform", Matrix),
                ("opacity", F), ("brush", P), ("options", U)]


class _Brush(Interface):
    color = method(8, P, result=None)


class _Target(Interface):
    # ID2D1DCRenderTarget, including ID2D1Resource and ID2D1RenderTarget.
    create_brush = method(8, P, P, P)
    stops = method(9, P, U, U, U, P)
    linear = method(10, P, P, P, P)
    create_layer = method(13, P, P)
    stroke_rect = method(18, P, P, F, P, result=None)
    fill_rect = method(19, P, P, result=None)
    stroke_shape = method(22, P, P, F, P, result=None)
    fill_shape = method(23, P, P, P, result=None)
    text = method(28, Point, P, P, U, result=None)
    transform = method(30, P, result=None)
    text_aa = method(34, U, result=None)
    rendering = method(36, P, result=None)
    push_layer = method(40, P, P, result=None)
    pop_layer = method(41, result=None)
    push_clip = method(45, P, U, result=None)
    pop_clip = method(46, result=None)
    clear = method(47, P, result=None)
    begin = method(48, result=None)
    end = method(49, P, P)
    dpi = method(51, F, F, result=None)
    bind = method(57, P, P)


_gdi = load_library("gdi32", (
    ("CreateCompatibleDC", P, (P,)), ("DeleteDC", I, (P,)),
    ("CreateDIBSection", P, (P, P, U, P, P, U)), ("DeleteObject", I, (P,)),
    ("SelectObject", P, (P, P)), ("BitBlt", I, (P, I, I, I, I, P, I, I, U)),
))
_publish = bind(ct.WinDLL("user32", use_last_error=True), "UpdateLayeredWindow",
                I, P, P, P, P, P, P, U, P, U)


def _color(rgb: int, alpha: float = 1.) -> Any:
    return (F * 4)((rgb >> 16 & 255) / 255, (rgb >> 8 & 255) / 255, (rgb & 255) / 255, alpha)


class Graphics:
    """Immutable resources shared by the two windows on one thread."""

    def __init__(self) -> None:
        self.factory, self.stroke = Factory(), Interface()
        create = bind(ct.WinDLL("d2d1"), "D2D1CreateFactory", I, U, P, P, P)
        check(create(0, iid("06152247-6f50-465a-9245-118bfd3b6007"), None, self.factory.out))
        self.factory.stroke(ref(_Stroke(2, 2, 2, 2, 2.)), None, 0, self.stroke.out)
        self.fonts = Fonts()
        self.icons: dict[str, Geometry] = {}

    def icon(self, name: str) -> Geometry:
        if name not in self.icons:
            from .desktop_icons import paths
            shape, sink = Geometry(), Sink()
            self.factory.path(shape.out)
            shape.open_sink(sink.out)
            for first, *commands in paths(name):
                sink.begin(Point(*first), 0)
                for command in commands:
                    if len(command) == 6:
                        sink.curve((F * 6)(*command))
                    else:
                        sink.line(Point(*command))
                sink.end(int(commands[-1][-2:] == first))
            sink.finish()
            self.icons[name] = shape
        return self.icons[name]

    def close(self) -> None:
        self.icons.clear()
        self.fonts.formats.clear()
        self.fonts.collection.close()
        self.fonts.write.close()
        self.stroke.close()
        self.factory.close()


class Surface:
    """D2D DC target over a top-down BGRA DIB. Win32 only presents pixels."""

    def __init__(self, graphics: Graphics, width: int, height: int, *,
                 scale: float = 1., layered: bool = False) -> None:
        if min(width, height, scale) <= 0 or width * height >= 100_000_000:
            raise ValueError("Invalid surface size")
        self.g, self.width, self.height, self.scale = graphics, width, height, scale
        self.layered, self.trimmed = layered, set[str]()
        self._lines: dict[tuple[Font, str, float], Line] = {}
        self._monitor: int | None = None
        self.target, self._ink, self.layer = _Target(), _Brush(), Interface()
        self.bits = P()
        with ExitStack() as stack:
            self.dc = _gdi.CreateCompatibleDC(None)
            if not self.dc:
                raise ct.WinError(ct.get_last_error())
            stack.callback(_gdi.DeleteDC, self.dc)
            header = _BitmapHeader(ct.sizeof(_BitmapHeader), width, -height, 1, 32)
            bitmap = _gdi.CreateDIBSection(self.dc, ref(header), 0, ref(self.bits), None, 0)
            if not bitmap:
                raise ct.WinError(ct.get_last_error())
            stack.callback(_gdi.DeleteObject, bitmap)
            original = _gdi.SelectObject(self.dc, bitmap)
            if not original:
                raise ct.WinError(ct.get_last_error())
            stack.callback(_gdi.SelectObject, self.dc, original)
            # B8G8R8A8_UNORM. Only the caption HWND needs premultiplied alpha.
            props = _Props(0, 87, 1 if layered else 3, scale * 96, scale * 96, 0, 0)
            graphics.factory.dc_target(ref(props), self.target.out)
            stack.callback(self.target.close)
            self.target.bind(self.dc, ref(wt.RECT(0, 0, width, height)))
            self.target.dpi(scale * 96, scale * 96)
            self.target.text_aa(2 if layered else 1)  # grayscale / ClearType
            self.target.create_brush(_color(0xffffff), None, self._ink.out)
            stack.callback(self._ink.close)
            stack.callback(self.layer.close)
            self._resources = stack.pop_all()

    def monitor(self, handle: int) -> None:
        if not self.layered and self._monitor != handle:
            params = self.g.fonts.rendering(handle)
            if params.ptr:
                self.target.rendering(params.ptr)
            self._monitor = handle

    def close(self) -> None:
        self._lines.clear()
        self._resources.close()

    def blit(self, dc: int) -> None:
        _gdi.BitBlt(dc, 0, 0, self.width, self.height, self.dc, 0, 0, 0x00cc0020)

    def publish(self, hwnd: int, x: int, y: int) -> None:
        if not _publish(hwnd, None, ref(wt.POINT(x, y)), ref(wt.SIZE(self.width, self.height)),
                        self.dc, ref(wt.POINT()), 0, ref(_Blend(0, 0, 255, 1)), 2):
            raise ct.WinError(ct.get_last_error())

    def brush(self, rgb: int, opacity: float = 1.) -> ct.c_void_p:
        self._ink.color(_color(rgb, opacity))
        return self._ink.ptr

    @contextmanager
    def frame(self, background: int, opacity: float = 1.):
        self.trimmed.clear()
        self.target.begin()
        try:
            self.target.clear(_color(background, opacity))
            yield self
        finally:
            self.target.end(None, None)

    def snap(self, x: float) -> float:
        return round(x * self.scale) / self.scale

    @contextmanager
    def clip(self, b: Rect):
        self.target.push_clip((F * 4)(*map(self.snap, (b.x, b.y, b.right, b.bottom))), 1)
        try:
            yield
        finally:
            self.target.pop_clip()

    def box(self, b: Rect, rgb: int, radius: float = 0., *, edge: float = 0., alpha: float = 1.) -> None:
        if b.w <= 0 or b.h <= 0 or alpha <= 0:
            return
        r = min(radius, b.w / 2, b.h / 2)
        shape = (F * 6)(*map(self.snap, (b.x, b.y, b.right, b.bottom)), r, r)
        if edge:
            self.target.stroke_rect(shape, self.brush(rgb, alpha), edge, self.g.stroke.ptr)
        else:
            self.target.fill_rect(shape, self.brush(rgb, alpha))

    def icon(self, name: str, cx: float, cy: float, size: float, color: int) -> None:
        if not name:
            return
        shape = self.g.icon(name)
        self.target.transform(ref(Matrix.move(self.snap(cx - size / 2), self.snap(cy - size / 2), size / 24)))
        try:
            self.target.stroke_shape(shape.ptr, self.brush(color), 1.85, self.g.stroke.ptr)
        finally:
            self.target.transform(ref(Matrix.move()))

    def gradient(self, b: Rect, radius: float, top: int, bottom: int) -> None:
        stops, brush = Interface(), Interface()
        coords = tuple(map(self.snap, (b.x, b.y, b.right, b.bottom)))
        try:
            colors = (F * 10)(0., *_color(top), 1., *_color(bottom))
            self.target.stops(colors, 2, 0, 0, stops.out)
            self.target.linear((F * 4)(*coords), None, stops.ptr, brush.out)
            self.target.fill_rect((F * 6)(*coords, radius, radius), brush.ptr)
        except OSError:
            self.box(b, top, radius)

    def shape(self, text: str, font: Font, width: float = 0.) -> Line:
        key = font, text, width
        if key not in self._lines:
            if len(self._lines) >= (64 if self.layered else 256):
                self._lines.clear()
            self._lines[key] = self.g.fonts.shape(font, text, width)
        return self._lines[key]

    def measure(self, text: str, font: Font) -> float:
        return self.shape(text, font).width if text else 0.

    def line_height(self, font: Font) -> int:
        return math.ceil(self.shape("国語，Ag" if font.chinese else "ДуgÉ", font).height)

    def label(self, b: Rect, text: str, font: Font, color: int, align: int = 0) -> None:
        if not text or b.w <= 0 or b.h <= 0:
            return
        line = self.shape(text, font)
        if line.width > b.w + .5:
            self.trimmed.add(text)
            line = self.shape(text, font, b.w)
        x = b.x + max(0., b.w - line.width) * align / 2
        origin = Point(self.snap(x), self.snap(b.cy - line.height / 2))
        self.target.text(origin, line.layout.ptr, self.brush(color), 0)

    def caption(self, x: float, cy: float, text: str, font: Font, color: int,
                opacity: float, stroke: int | None) -> None:
        if not text or opacity <= 0:
            return
        line = self.shape(text, font)
        origin = Point(self.snap(x), self.snap(cy - line.height / 2))
        shape = trace(self.g.factory, line) if stroke is not None else None
        if shape is None or stroke is None:
            self.target.text(origin, line.layout.ptr, self.brush(color, opacity), 0)
            return
        # Composite the opaque outline and fill together so the stroke cannot
        # bleed through a partially transparent foreground.
        t = self.target
        if opacity < 1:
            if not self.layer.ptr:
                t.create_layer(None, self.layer.out)
            bounds = (F * 4)(0., 0., self.width, self.height)
            t.push_layer(ref(_Layer(bounds, None, 0, Matrix.move(), opacity)), self.layer.ptr)
        try:
            t.transform(ref(Matrix.move(origin.x, origin.y)))
            t.stroke_shape(shape.ptr, self.brush(stroke), 2 * font.edge, self.g.stroke.ptr)
            t.fill_shape(shape.ptr, self.brush(color), None)
        finally:
            t.transform(ref(Matrix.move()))
            if opacity < 1:
                t.pop_layer()
