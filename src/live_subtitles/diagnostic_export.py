"""Create one daily support ZIP with a separate folder for each recording."""
from __future__ import annotations

import ctypes
import json
import os
import subprocess
import time
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from uuid import UUID, uuid4
from zipfile import ZIP_DEFLATED, ZipFile

from . import __version__
from .daily_diagnostics import collect_day
from .diagnostic_logging import diagnostic_logger
from .runtime_paths import log_directory


@dataclass(frozen=True)
class ExportResult:
    path: Path
    subtitles: bool
    incomplete: bool


ExportLogs = Callable[[], Future[ExportResult]]


def downloads_directory() -> Path:
    """Respect a Downloads folder redirected to another drive."""
    if override := os.environ.get("RU_ZH_DOWNLOADS"):
        return Path(override).expanduser().resolve()
    if os.name != "nt":
        return Path.home() / "Downloads"
    folder = UUID("374DE290-123F-4565-9164-39C4925E467B")
    value = ctypes.c_wchar_p()
    shell = ctypes.WinDLL("shell32")
    try:
        status = shell.SHGetKnownFolderPath(folder.bytes_le, 0, None, ctypes.byref(value))
        if status or not value.value:
            raise OSError("Cannot locate the Windows Downloads folder")
        return Path(value.value)
    finally:
        if value:
            ctypes.windll.ole32.CoTaskMemFree(value)


def create_bundle(logs: Path, directory: Path, current: Path | None, destination: Path,
                  metrics: dict, *, threads_saved: bool = True, now: datetime | None = None) -> ExportResult:
    now = now or datetime.now()
    missing: list[str] = []
    sessions, general = collect_day(logs, directory, now.date(), missing)
    files = {f"general/{name}": bytes(payload) for name, payload in general.logs.items()}
    index = []
    ordered = sorted(sessions.items(), key=lambda item: (item[1].started, item[0]))
    for number, (sid, session) in enumerate(ordered, 1):
        folder = f"{number:02d}_{session.started:%H-%M-%S}"
        index.append({"folder": folder, "session": sid, "started": session.started.isoformat(),
                      "subtitles": sorted(session.files), "logs": sorted(session.logs)})
        for name, content in session.files.items():
            files[f"{folder}/subtitles/{name}"] = content
        for name, payload in session.logs.items():
            files[f"{folder}/logs/{name}"] = bytes(payload)
        if not session.files and not session.logs:
            files[f"{folder}/"] = b""
    if not files:
        raise OSError("No diagnostics or subtitles available for today")
    has_srt = any(session.files for session in sessions.values())
    summary = {"version": __version__, "exported_at": now.astimezone().isoformat(),
               "date": now.date().isoformat(), "recordings": index,
               "latest_srt": current.name if current and any(current.name in s.files for s in sessions.values()) else None,
               "threads_saved": threads_saved, "unreadable": missing, "metrics": metrics}
    destination.mkdir(parents=True, exist_ok=True)
    target = destination / f"LiveSubtitles-{now:%Y%m%d-%H%M%S}-{uuid4().hex[:8]}.zip"
    # Publish only after the central directory is complete. Windows rename
    # rejects existing destinations, including an earlier teacher export.
    staging = target.with_suffix(".zip.part")
    with ZipFile(staging, "x", compression=ZIP_DEFLATED, compresslevel=3) as archive:
        archive.writestr("summary.json", json.dumps(summary, ensure_ascii=False, indent=2))
        for name, data in files.items():
            archive.writestr(name, data)
    if target.exists():
        raise FileExistsError(target)
    staging.rename(target)
    return ExportResult(target, has_srt, bool(missing) or not threads_saved)


def _export(directory: Path, current: Path | None, metrics: dict, threads_saved: bool,
            worker_running: bool, now: datetime) -> ExportResult:
    if worker_running:
        # The worker checks for a stack-dump request every 25 ms.
        time.sleep(.25)
    bundle = create_bundle(log_directory(), directory, current, downloads_directory(), metrics,
                           threads_saved=threads_saved, now=now)
    if os.name == "nt" and not os.environ.get("RU_ZH_DOWNLOADS"):
        try:
            explorer = Path(os.environ["SystemRoot"]) / "explorer.exe"
            subprocess.Popen([str(explorer), "/select,", str(bundle.path)])
        except (KeyError, OSError):
            diagnostic_logger().warning("ZIP saved but Explorer could not select it")
    return bundle


def start_export(directory: Path, current: Path | None, metrics: dict, threads_saved: bool,
                 worker_running: bool) -> Future[ExportResult]:
    # No Tk objects cross the thread boundary. Closing Settings does not cancel a write.
    pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="log-export")
    try:
        return pool.submit(_export, directory, current, metrics, threads_saved, worker_running, datetime.now())
    finally:
        pool.shutdown(wait=False)
