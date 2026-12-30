"""Windows DirectWrite ABI, line shaping and per-run vector outlines.

All COM interfaces here belong to the UI thread. Slot numbers include the
inherited IUnknown methods (Windows SDK dwrite.h, dwrite_3.h and d2d1.h).
"""
from __future__ import annotations

import ctypes as ct
from dataclasses import dataclass
from functools import lru_cache
from typing import Any, NamedTuple
from uuid import UUID

from .win32 import bind

P, F, U, I, W = ct.c_void_p, ct.c_float, ct.c_uint32, ct.c_int32, ct.c_wchar_p
ref = ct.byref


def iid(value: str) -> Any:
    return (ct.c_uint32 * 4).from_buffer_copy(UUID(value).bytes_le)


def check(result: int) -> None:
    if result < 0:
        raise OSError(f"Windows graphics error 0x{result & 0xffffffff:08x}")


class Interface:
    """One owned COM reference, either filled by an out parameter or empty."""

    def __init__(self) -> None:
        self.ptr = P()

    @property
    def out(self) -> Any:
        return ref(self.ptr)

    def close(self) -> None:
        if self.ptr.value:
            call(self.ptr, 2, U, ())
            self.ptr.value = None

    __del__ = close


@lru_cache(maxsize=192)
def _method(address: int, result: Any, signature: tuple[Any, ...]) -> Any:
    return ct.WINFUNCTYPE(result, P, *signature)(address)


def call(ptr: Any, index: int, result: Any, signature: tuple[Any, ...], *args: Any) -> Any:
    # Casting an owned ctypes pointer into another pointer creates a reference
    # cycle. Read the vtable at the borrowed address for this call instead.
    address = ptr.value if isinstance(ptr, P) else ptr
    if not address:
        raise ValueError("Empty graphics interface")
    table = ct.POINTER(P).from_address(address)
    return _method(table[index], result, signature)(ptr, *args)


def method(index: int, *signature: Any, result: Any = I) -> Any:
    """Declare a typed vtable slot. The default return type is HRESULT."""
    def invoke(owner: Interface, *args: Any) -> Any:
        status = call(owner.ptr, index, result, signature, *args)
        if result is I:
            check(status)
        return status
    return invoke


class Point(ct.Structure):
    _fields_ = [("x", F), ("y", F)]


class Matrix(ct.Structure):
    _fields_ = [(name, F) for name in ("xx", "xy", "yx", "yy", "x", "y")]

    @classmethod
    def move(cls, x: float = 0, y: float = 0, scale: float = 1) -> Matrix:
        return cls(scale, 0, 0, scale, x, y)


class TextRange(ct.Structure):
    _fields_ = [("start", U), ("length", U)]


class Axis(ct.Structure):
    _fields_ = [("tag", U), ("value", F)]


class Metrics(ct.Structure):
    _fields_ = [(k, F) for k in ("x", "y", "ink", "width", "height", "max_width", "max_height")] + [
        ("depth", U), ("lines", U)]


class GlyphRun(ct.Structure):
    _fields_ = [("face", P), ("em", F), ("count", U), ("indices", P),
                ("advances", P), ("offsets", P), ("sideways", I), ("bidi", U)]


class Factory(Interface):
    group = method(8, U, P, U, P)
    transformed = method(9, P, P, P)
    path = method(10, P)
    stroke = method(11, P, P, U, P)
    dc_target = method(16, P, P)


class Geometry(Interface):
    open_sink = method(17, P)


class Sink(Interface):
    begin = method(5, Point, U, result=None)
    end = method(8, U, result=None)
    finish = method(9)
    line = method(10, Point, result=None)
    curve = method(11, P, result=None)


class _Write(Interface):
    fonts = method(3, P, I)
    rendering = method(10, P)
    monitor = method(11, P, P)
    custom = method(12, F, F, F, U, U, P)
    format = method(15, W, P, U, U, U, F, W, P)
    layout = method(18, W, U, P, F, F, P)
    ellipsis = method(20, P, P)


class _Collection(Interface):
    find = method(5, W, P, P)


class _Format(Interface):
    query = method(0, P, P)
    wrap = method(5, U)
    axes = method(38, P, U)  # IDWriteTextFormat3 only


class _Layout(Interface):
    trim = method(9, P, P)
    family = method(31, W, TextRange)
    locale = method(41, W, TextRange)
    draw = method(58, P, P, F, F)
    metrics = method(60, P)


class Font(NamedTuple):
    size: int
    weight: int = 400
    chinese: bool = False

    @property
    def edge(self) -> float:
        return min(4.8, max(1., self.size * .044))


@dataclass
class Line:
    layout: _Layout
    width: float
    height: float
    outline: Geometry | None = None
    traced: bool = False


def han_ranges(text: str):
    """DirectWrite addresses UTF-16 units, including surrogate pairs."""
    start = None
    offset = 0
    for char in text + "\0":
        code = ord(char)
        if (0x3000 <= code <= 0x303f or 0x3400 <= code <= 0x9fff or 0xf900 <= code <= 0xfaff
                or 0xff01 <= code <= 0xff60 or 0x20000 <= code <= 0x323af):
            if start is None:
                start = offset
        elif start is not None:
            yield TextRange(start, offset - start)
            start = None
        offset += 1 + (code > 0xffff)


class Fonts:
    def __init__(self) -> None:
        self.write, self.collection = _Write(), _Collection()
        create = bind(ct.WinDLL("dwrite"), "DWriteCreateFactory", I, U, P, P)
        check(create(0, iid("b859ee5a-d838-4b5b-a2e8-1adc7d93db48"), self.write.out))
        self.write.fonts(self.collection.out, False)
        self.ui = self._first("Segoe UI Variable Text", "Segoe UI", "Arial")
        self.chinese = self._first("Noto Sans SC", "Source Han Sans SC", "Noto Sans CJK SC",
                                   "Microsoft YaHei UI", "Microsoft YaHei", "DengXian",
                                   "Microsoft JhengHei UI", "SimHei", self.ui)
        self.formats: dict[Font, _Format] = {}

    def _first(self, *names: str) -> str:
        for name in names:
            index, exists = U(), I()
            self.collection.find(name, ref(index), ref(exists))
            if exists.value:
                return name
        return "Segoe UI"

    def rendering(self, monitor: int | None) -> Interface:
        standard, custom = Interface(), Interface()
        try:
            if monitor:
                self.write.monitor(monitor, standard.out)
            else:
                self.write.rendering(standard.out)
            gamma, contrast, level = [call(standard.ptr, idx, F, ()) for idx in (3, 4, 5)]
            geometry = call(standard.ptr, 6, U, ())
            self.write.custom(gamma, contrast, min(level, .42), geometry, 5, custom.out)
            return custom
        except OSError:
            return standard

    def format(self, font: Font) -> _Format:
        if font in self.formats:
            return self.formats[font]
        result = _Format()
        name, locale = (self.chinese, "zh-CN") if font.chinese else (self.ui, "en-US")
        self.write.format(name, self.collection.ptr, font.weight, 0, 5, font.size, locale, result.out)
        result.wrap(1)  # NO_WRAP, pagination owns all line breaks.
        variable = _Format()
        try:
            result.query(iid("6D3B5641-E550-430D-A85B-B7BF48A93427"), variable.out)
            variable.axes(ref(Axis(int.from_bytes(b"wght", "little"), font.weight)), 1)
        except OSError:
            pass  # Older Windows versions use the weight supplied to CreateTextFormat.
        if len(self.formats) >= 256:
            self.formats.clear()
        self.formats[font] = result
        return result

    def shape(self, font: Font, text: str, width: float = 0.) -> Line:
        fmt, layout, metrics = self.format(font), _Layout(), Metrics()
        length = len(text.encode("utf-16-le", "surrogatepass")) // 2
        self.write.layout(text, length, fmt.ptr, width or 1_000_000., 65535., layout.out)
        if not font.chinese and not text.isascii():
            for span in han_ranges(text):
                layout.family(self.chinese, span)
                layout.locale("zh-CN", span)
        if width:
            sign = Interface()
            self.write.ellipsis(fmt.ptr, sign.out)
            layout.trim((U * 3)(1, 0, 0), sign.ptr)
        layout.metrics(ref(metrics))
        return Line(layout, metrics.width, metrics.height)


# IDWriteTextRenderer callbacks are synchronous during IDWriteTextLayout::Draw.
# Do not retain the run pointers or use a Python object as a native font face.
_RENDERER_IDS = {UUID(s).bytes_le for s in (
    "00000000-0000-0000-c000-000000000046", "eaf3a2da-ecf4-4d24-b644-b34f6842024b",
    "ef8a8135-5cc6-45fe-8825-c5a0724eb819")}


def trace(factory: Factory, line: Line) -> Geometry | None:
    if line.traced:
        return line.outline
    parts: list[Geometry] = []

    def query(self: int, riid: int, out: Any) -> int:
        if ct.string_at(riid, 16) not in _RENDERER_IDS:
            out[0] = None
            return -2147467262
        out[0] = self
        return 0

    def glyphs(_this, _ctx, x, y, _mode, run, _description, _effect) -> int:
        try:
            glyph = run.contents
            if not glyph.count:
                return 0
            if not glyph.face or not glyph.indices:
                return -2147467261
            path, sink, part = Geometry(), Sink(), Geometry()
            factory.path(path.out)
            path.open_sink(sink.out)
            check(call(glyph.face, 14, I, (F, P, P, P, U, I, I, P), glyph.em, glyph.indices,
                       glyph.advances, glyph.offsets, glyph.count, glyph.sideways, glyph.bidi & 1, sink.ptr))
            sink.finish()
            factory.transformed(path.ptr, ref(Matrix.move(x, y)), part.out)
            parts.append(part)
            return 0
        except Exception:
            # Never unwind Python exceptions across a native callback boundary.
            return -2147467259

    def assign(value: Any):
        def set_value(_this, _ctx, out):
            out[0] = value
            return 0
        return set_value

    # Stack-scoped renderer. DirectWrite borrows it only until Draw returns.
    callbacks = (
        ct.WINFUNCTYPE(I, P, P, ct.POINTER(P))(query),
        ct.WINFUNCTYPE(U, P)(lambda _: 2),
        ct.WINFUNCTYPE(U, P)(lambda _: 1),
        ct.WINFUNCTYPE(I, P, P, ct.POINTER(I))(assign(1)),
        ct.WINFUNCTYPE(I, P, P, ct.POINTER(Matrix))(assign(Matrix.move())),
        ct.WINFUNCTYPE(I, P, P, ct.POINTER(F))(assign(1.)),
        ct.WINFUNCTYPE(I, P, P, F, F, U, ct.POINTER(GlyphRun), P, P)(glyphs),
        ct.WINFUNCTYPE(I, P, P, F, F, P, P)(lambda *_: -2147467263),
        ct.WINFUNCTYPE(I, P, P, F, F, P, P)(lambda *_: -2147467263),
        ct.WINFUNCTYPE(I, P, P, F, F, P, I, I, P)(lambda *_: -2147467263),
    )
    vtable = (P * len(callbacks))(*(P.from_buffer(cb).value for cb in callbacks))
    renderer = P(ct.addressof(vtable))
    line.traced = True
    try:
        line.layout.draw(None, ref(renderer), 0, 0)
        if parts:
            group = Geometry()
            factory.group(1, (P * len(parts))(*(part.ptr for part in parts)), len(parts), group.out)
            line.outline = group
    except OSError:
        # A bitmap-only fallback face can still be drawn by DrawTextLayout.
        return None
    return line.outline
