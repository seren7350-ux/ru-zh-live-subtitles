"""Best-effort crash and stall stacks; never capture frame locals or audio."""
from __future__ import annotations

import faulthandler
import os
import re
import stat
import sys
import traceback
from collections import defaultdict
from contextlib import contextmanager
from pathlib import Path
from typing import BinaryIO

from .diagnostic_logging import diagnostic_logger, diagnostic_write_failures
from .runtime_paths import log_directory

_sink: BinaryIO | None = None
_header: bytes | None = None
_watchdog_failed = False
_watchdog_pauses = 0
_LOG_NAME = re.compile(r"(worker|fault-gui|fault-worker|launcher)-([1-9]\d{0,9})\.log(?:\.[12])?")
_RETAIN_FILES = 20


def _process_alive(pid: int) -> bool:
    if pid == os.getpid() or pid > 0xFFFFFFFF:
        return True
    if os.name != "nt":
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        except (OSError, OverflowError):
            pass
        return True
    import ctypes
    from ctypes import wintypes
    api = ctypes.WinDLL("kernel32", use_last_error=True)
    api.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    api.OpenProcess.restype = wintypes.HANDLE
    api.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    api.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = api.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE only
    if not handle:
        return ctypes.get_last_error() != 87  # Keep inaccessible processes.
    try:
        return api.WaitForSingleObject(handle, 0) != 0
    finally:
        api.CloseHandle(handle)


def _prune_logs(directory: Path) -> None:
    """Only remove recognized historical files owned by exited processes."""
    groups: dict[str, list[tuple[int, int, Path]]] = defaultdict(list)
    for path in directory.iterdir():
        match = _LOG_NAME.fullmatch(path.name)
        if not match:
            continue
        try:
            info = path.lstat()
        except OSError:
            # A worker may have removed its own empty log since enumeration.
            continue
        if stat.S_ISREG(info.st_mode):
            groups[match[1]].append((info.st_mtime_ns, int(match[2]), path))
    for files in groups.values():
        for _, pid, path in sorted(files, reverse=True)[_RETAIN_FILES:]:
            try:
                if not _process_alive(pid):
                    path.unlink()
            except OSError:
                pass


def enable_fault_diagnostics(role: str) -> None:
    global _sink, _header
    if _sink is not None:
        return
    # Separate process files: never rotate/close a handle underneath a signal
    # handler. Native output can include source paths, but never frame locals.
    stream = None
    try:
        directory = log_directory()
        directory.mkdir(parents=True, exist_ok=True)
        try:
            _prune_logs(directory)
        except OSError:
            pass
        path = directory / f"fault-{role}-{os.getpid()}.log"
        header = f"role={role} pid={os.getpid()} parent={os.getppid()}\n".encode()
        stream = path.open("ab", buffering=0)
        stream.write(header)
        faulthandler.enable(file=stream, all_threads=True)
    except (OSError, RuntimeError, ValueError):
        if stream is not None:
            stream.close()
        diagnostic_logger().warning("Native fault capture unavailable", exc_info=True)
        return
    _sink = stream
    _header = header
    diagnostic_logger().info("Native fault capture enabled; file=%s", path.name)


def arm_gui_watchdog() -> None:
    global _watchdog_failed
    if _sink is None or _watchdog_pauses:
        return
    try:
        faulthandler.dump_traceback_later(15, repeat=False, file=_sink, exit=False)
    except (OSError, RuntimeError, ValueError):
        if not _watchdog_failed:
            diagnostic_logger().warning("GUI watchdog unavailable; continuing the session", exc_info=True)
        _watchdog_failed = True
    else:
        _watchdog_failed = False


@contextmanager
def pause_gui_watchdog():
    """A native modal dialog can pause Tk timers until the user responds."""
    global _watchdog_pauses
    if not _watchdog_pauses and _sink is not None:
        faulthandler.cancel_dump_traceback_later()
    _watchdog_pauses += 1
    try:
        yield
    finally:
        _watchdog_pauses -= 1
        if not _watchdog_pauses:
            arm_gui_watchdog()


def close_fault_diagnostics() -> None:
    global _sink, _header
    if _sink is None:
        return
    faulthandler.cancel_dump_traceback_later()
    faulthandler.disable()
    sink, _sink = _sink, None
    header, _header = _header, None
    sink.close()
    if header:
        try:
            path = Path(sink.name)
            if not path.is_symlink() and path.stat().st_size == len(header) and path.read_bytes() == header:
                path.unlink()
        except OSError:
            pass


def dump_threads() -> bool:
    logger = diagnostic_logger()
    failures = diagnostic_write_failures()
    if failures is None:
        return False
    for ident, frame in sys._current_frames().items():
        # Stack function/line locations only. No source line or local values.
        frames = traceback.extract_stack(frame)
        locations = "\n".join(f"{f.filename}:{f.lineno} in {f.name}" for f in frames)
        logger.info("Requested thread diagnostic; thread_id=%s\n%s", ident, locations)
    return failures == diagnostic_write_failures()
