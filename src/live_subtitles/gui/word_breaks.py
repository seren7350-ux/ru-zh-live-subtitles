"""Use the same system ICU word boundaries as the native caption engine."""
from __future__ import annotations

import ctypes as c
from functools import lru_cache
import sys


@lru_cache(maxsize=1)
def _word_api() -> c.CDLL | None:
    try:
        if sys.platform == "win32":
            # LOAD_LIBRARY_SEARCH_SYSTEM32. Never search the current directory.
            icu = c.CDLL("icu.dll", winmode=0x800)
        elif sys.platform == "darwin":
            # macOS ships libicucore in the dyld shared cache.
            icu = c.CDLL("/usr/lib/libicucore.A.dylib")
        else:
            return None
        icu.ubrk_open.argtypes = [c.c_int, c.c_char_p, c.POINTER(c.c_uint16),
                                  c.c_int32, c.POINTER(c.c_int32)]
        icu.ubrk_open.restype = c.c_void_p
        icu.ubrk_next.argtypes = [c.c_void_p]
        icu.ubrk_next.restype = c.c_int32
        icu.ubrk_close.argtypes = [c.c_void_p]
        icu.ubrk_close.restype = None
        return icu
    except (AttributeError, OSError):
        return None


def word_boundaries(text: str) -> set[int] | None:
    """Return Python offsets. ICU counts UTF-16 units, including surrogate pairs."""
    icu = _word_api()
    if not icu or not text:
        return None
    data = text.encode("utf-16-le", errors="surrogatepass")
    count = len(data) // 2
    buffer = (c.c_uint16 * count).from_buffer_copy(data)
    status = c.c_int32()
    iterator = icu.ubrk_open(1, b"zh", buffer, count, c.byref(status))  # UBRK_WORD
    if not iterator:
        return None
    try:
        if status.value > 0:
            return None
        boundaries: set[int] = set()
        offset = 0
        end = icu.ubrk_next(iterator)
        for i, char in enumerate(text, 1):
            offset += 2 if ord(char) > 0xffff else 1
            if offset == end:
                boundaries.add(i)
                end = icu.ubrk_next(iterator)
        return boundaries if len(text) in boundaries else None
    finally:
        icu.ubrk_close(iterator)
