"""Group one local day's saved captions and diagnostic records by recording."""
from __future__ import annotations

import re
import stat
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path


_LOG = re.compile(r"(?:application|demo|(?:launcher|worker|fault-gui|fault-worker)-[0-9]+)\.log(?:\.[12])?")
_SRT = re.compile(r"subtitles-(\d{8}-\d{6})-([0-9a-f]{32})\.srt")
_HEADER = re.compile(rb"(?m)^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)(?:[,.]\d+)? ")
_SESSION = re.compile(rb"\bsession=([0-9a-f]{32})\b")
_PID = re.compile(rb"\bpid=(\d+)\b")


@dataclass
class Recording:
    started: datetime
    files: dict[str, bytes] = field(default_factory=dict)
    logs: dict[str, bytearray] = field(default_factory=dict)

    def append(self, name: str, data: bytes) -> None:
        self.logs.setdefault(name, bytearray()).extend(data)


def _regular(path: Path) -> bool:
    return stat.S_ISREG(path.lstat().st_mode)


def _read_subtitles(directory: Path, day: date, missing: list[str]) -> dict[str, Recording]:
    sessions: dict[str, Recording] = {}
    prefix = day.strftime("%Y%m%d-")
    for parent in (directory, directory / "russian"):
        try:
            if parent.is_symlink() or not parent.exists():
                continue
            for path in parent.iterdir():
                match = _SRT.fullmatch(path.name)
                if not match or not match[1].startswith(prefix):
                    continue
                try:
                    started = datetime.strptime(match[1], "%Y%m%d-%H%M%S")
                    if not _regular(path):
                        continue
                    session = sessions.setdefault(match[2], Recording(started))
                    payload = path.read_bytes()
                    if payload:
                        session.files[path.relative_to(directory).as_posix()] = payload
                except (OSError, ValueError):
                    missing.append(path.name)
        except OSError:
            missing.append("subtitles" if parent == directory else "russian")
    return sessions


def _read_logs(logs: Path, day: date, missing: list[str]) -> tuple[dict[str, Recording], Recording]:
    sessions: dict[str, Recording] = {}
    general = Recording(datetime.combine(day, datetime.min.time()))
    active: dict[tuple[str, bytes], str] = {}
    pending: dict[tuple[str, bytes], tuple[str, bytes]] = {}
    worker_ids: dict[bytes, set[str]] = defaultdict(set)
    faults: list[tuple[str, bytes]] = []
    # Within each process read .2, .1, then the current log. One application
    # file can span many days, and one worker filename can span many starts.
    try:
        names = [p for p in logs.iterdir() if _LOG.fullmatch(p.name)]
    except OSError:
        missing.append("logs")
        return sessions, general
    names.sort(key=lambda p: (p.name.split(".log")[0], -int(p.name[-1]) if p.name[-1].isdigit() else 0))
    today = day.isoformat().encode()
    for path in names:
        try:
            if not _regular(path):
                continue
            data = path.read_bytes()
            headers = list(_HEADER.finditer(data))
            if not headers:
                # Native crash dumps have no wall-clock timestamps.
                if data and datetime.fromtimestamp(path.stat().st_mtime).date() == day:
                    faults.append((path.name, data))
                continue
        except OSError:
            missing.append(path.name)
            continue
        source = path.name.split(".log")[0]
        for i, header in enumerate(headers):
            if not header[1].startswith(today):
                continue
            # Keep tracebacks and thread stacks with the record that introduced them.
            stop = headers[i + 1].start() if i + 1 < len(headers) else len(data)
            record = data[header.start():stop]
            first = record.partition(b"\n")[0]
            pid = _PID.search(first)
            key = (source, pid[1] if pid else b"")
            if b"Subtitle session start requested" in first:
                active.pop(key, None)
                if key in pending:
                    general.append(*pending.pop(key))
                pending[key] = (path.name, record)
                continue
            match = _SESSION.search(first)
            if match:
                active[key] = match[1].decode()
            sid = active.get(key)
            if sid is None:
                general.append(path.name, record)
                continue
            if sid not in sessions:
                try:
                    sessions[sid] = Recording(datetime.fromisoformat(header[1].decode()))
                except ValueError:
                    general.append(path.name, record)
                    active.pop(key, None)
                    continue
            session = sessions[sid]
            if key in pending:
                session.append(*pending.pop(key))
            session.append(path.name, record)
            if source.startswith("worker-") and pid:
                worker_ids[pid[1]].add(sid)
            if b"Worker process exited;" in first or b"Subtitle session stopped;" in first:
                active.pop(key, None)
    for item in pending.values():
        general.append(*item)
    for name, payload in faults:
        worker = re.fullmatch(r"fault-worker-(\d+)\.log", name)
        ids = worker_ids.get(worker[1].encode()) if worker else None
        target = sessions[next(iter(ids))] if ids and len(ids) == 1 else general
        target.append(name, payload)
    return sessions, general


def collect_day(logs: Path, directory: Path, day: date, missing: list[str]) -> tuple[dict[str, Recording], Recording]:
    captions = _read_subtitles(directory, day, missing)
    sessions, general = _read_logs(logs, day, missing)
    # Older releases created a separate random ID for the SRT. The GUI logged
    # worker startup just before creating that file. Only accept a unique
    # match in both directions; never guess between simultaneous recordings.
    old = captions.keys() - sessions.keys()
    candidates: dict[str, list[str]] = defaultdict(list)
    owners: dict[str, list[str]] = defaultdict(list)
    for sid in sessions.keys() - captions.keys():
        for key in old:
            if 0 <= (captions[key].started - sessions[sid].started).total_seconds() <= 2:
                candidates[sid].append(key)
                owners[key].append(sid)
    for sid, session in sessions.items():
        if sid in captions:
            session.files = captions.pop(sid).files
        elif matches := candidates.get(sid):
            if len(matches) == 1 and len(owners[matches[0]]) == 1:
                session.files = captions.pop(matches[0]).files
            else:
                for name, data in session.logs.items():
                    general.append(name, bytes(data))
                session.logs.clear()
    return {**{key: s for key, s in sessions.items() if s.logs}, **captions}, general
