"""Typed ctypes entry points shared by the Windows GUI components."""

import ctypes
from ctypes import wintypes


def bind(library, name, result, *arguments):
    function = getattr(library, name)
    function.restype, function.argtypes = result, arguments
    return function


def load_library(name, signatures):
    library = ctypes.WinDLL(name, use_last_error=True)
    for function, result, arguments in signatures:
        bind(library, function, result, *arguments)
    return library


def window_api(*extra_signatures):
    hwnd = wintypes.HWND
    return load_library("user32", (
        ("GetAncestor", hwnd, (hwnd, wintypes.UINT)),
        ("GetWindow", hwnd, (hwnd, wintypes.UINT)),
        ("GetWindowLongW", wintypes.LONG, (hwnd, ctypes.c_int)),
        ("SetWindowLongW", wintypes.LONG, (hwnd, ctypes.c_int, wintypes.LONG)),
        ("IsWindowVisible", wintypes.BOOL, (hwnd,)),
        ("SetWindowPos", wintypes.BOOL, (hwnd, hwnd, *([ctypes.c_int] * 4), wintypes.UINT)),
        *extra_signatures,
    ))


def window_long_ptr_setter(api):
    setter = "SetWindowLongPtrW" if ctypes.sizeof(ctypes.c_void_p) == 8 else "SetWindowLongW"
    return bind(api, setter, ctypes.c_ssize_t, wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t)


def checked_window_long(function, hwnd, index, *value):
    """Get/SetWindowLong may return zero on success. Only last-error distinguishes it."""
    ctypes.set_last_error(0)
    result = function(hwnd, index, *value)
    if not result and (error := ctypes.get_last_error()):
        raise ctypes.WinError(error)
    return result
