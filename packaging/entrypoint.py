"""Minimal PyInstaller entry point; keep freeze support before project imports."""

from contextlib import contextmanager
import ctypes
from ctypes import wintypes
import multiprocessing


APP_MUTEX = r"Local\RuZhLiveSubtitles.Running"


@contextmanager
def running_application():
    """Keep Inno Setup's AppMutex alive in every frozen process, including workers."""
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
    kernel.CreateMutexW.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.CloseHandle.restype = wintypes.BOOL
    # Only its presence matters. Launcher election uses a separate, short-lived lock.
    handle = kernel.CreateMutexW(None, False, APP_MUTEX)
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        yield
    finally:
        kernel.CloseHandle(handle)


def main() -> int:
    from live_subtitles.frozen_entry import main as frozen_main

    return frozen_main()


if __name__ == "__main__":
    with running_application():
        multiprocessing.freeze_support()
        raise SystemExit(main())
