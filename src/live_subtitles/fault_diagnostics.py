"""Best-effort crash and stall stacks; never capture frame locals or audio."""
from __future__ import annotations

import faulthandler
import os
import sys
import traceback
from typing import BinaryIO

from .diagnostic_logging import diagnostic_logger, diagnostic_write_failures
from .runtime_paths import log_directory

_sink: BinaryIO | None = None
_watchdog_failed = False


def enable_fault_diagnostics(role: str) -> None:
    global _sink
    if _sink is not None:
        return
    # Separate process files: never rotate/close a handle underneath a signal
    # handler. Native output can include source paths, but never frame locals.
    stream = None
    try:
        directory = log_directory()
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / f"fault-{role}-{os.getpid()}.log"
        stream = path.open("ab", buffering=0)
        stream.write(f"role={role} pid={os.getpid()} parent={os.getppid()}\n".encode())
        faulthandler.enable(file=stream, all_threads=True)
    except (OSError, RuntimeError, ValueError):
        if stream is not None:
            stream.close()
        diagnostic_logger().warning("Native fault capture unavailable", exc_info=True)
        return
    _sink = stream
    diagnostic_logger().info("Native fault capture enabled; file=%s", path.name)


def arm_gui_watchdog() -> None:
    global _watchdog_failed
    if _sink is None:
        return
    try:
        faulthandler.dump_traceback_later(15, repeat=False, file=_sink, exit=False)
    except (OSError, RuntimeError, ValueError):
        if not _watchdog_failed:
            diagnostic_logger().warning("GUI watchdog unavailable; continuing the session", exc_info=True)
        _watchdog_failed = True
    else:
        _watchdog_failed = False


def close_fault_diagnostics() -> None:
    global _sink
    if _sink is None:
        return
    faulthandler.cancel_dump_traceback_later()
    faulthandler.disable()
    _sink.close()
    _sink = None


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
