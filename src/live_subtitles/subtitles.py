"""Incremental UTF-8 SRT output using offsets on the captured audio timeline."""

from __future__ import annotations

import math
import os
from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from uuid import UUID, uuid4
from collections.abc import Callable

from .diagnostic_logging import diagnostic_logger


def _milliseconds(seconds: float | None) -> int:
    if seconds is None or not math.isfinite(seconds) or seconds < 0:
        raise ValueError("SRT audio timestamps must be finite and nonnegative.")
    # Decimal avoids floating-point artifacts at a millisecond rollover.
    return int((Decimal(str(seconds)) * 1000).to_integral_value(rounding=ROUND_HALF_UP))


def _timestamp(milliseconds: int) -> str:
    seconds, millis = divmod(milliseconds, 1000)
    minutes, secs = divmod(seconds, 60)
    hours, mins = divmod(minutes, 60)
    return f"{hours:02d}:{mins:02d}:{secs:02d},{millis:03d}"


class SrtSession:
    """One output file per Start; one caller owns a session on the GUI thread.

    Each append closes its file before returning, so already written captions
    survive an engine or application process exit. This does not promise
    durability against power loss or a filesystem failure.
    """

    def __init__(self, path: Path) -> None:
        self.path = path
        self._last_index = 0
        self._cue_count = 0
        self._length = 0
        self._file = path.stat()
        self._tail = b""
        self._failed = False

    @classmethod
    def create(cls, directory: Path, *, session_id: UUID | None = None) -> SrtSession:
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        return cls._create_file(directory, f"subtitles-{stamp}-{(session_id or uuid4()).hex}.srt")

    @classmethod
    def _create_file(cls, directory: Path, filename: str) -> SrtSession:
        directory = Path(directory).expanduser()
        directory.mkdir(parents=True, exist_ok=True)
        path = directory.resolve(strict=True) / filename
        # Exclusive creation never replaces an earlier session or user file.
        with path.open("xb"):
            pass
        return cls(path.resolve(strict=True))

    def append(
        self,
        index: int,
        start_seconds: float | None,
        end_seconds: float | None,
        russian_text: str,
        chinese_text: str,
    ) -> bool:
        if self._failed:
            raise OSError("SRT output is unavailable after a previous write failure.")
        if index <= self._last_index:
            return False
        start = _milliseconds(start_seconds)
        end = _milliseconds(end_seconds)
        if end <= start:
            raise ValueError("SRT audio end must be later than start at millisecond precision.")
        lines = [" ".join(text.split()) for text in (russian_text, chinese_text)]
        text = "\n".join(line for line in lines if line)
        if not text:
            raise ValueError("SRT cues require nonempty subtitle text.")
        cue = (
            f"{self._cue_count + 1}\n{_timestamp(start)} --> {_timestamp(end)}\n"
            f"{text}\n\n"
        ).encode("utf-8")
        try:
            with self.path.open("r+b", buffering=0) as stream:
                current = os.fstat(stream.fileno())
                # Editors may replace a file outright or rewrite its last line
                # without changing its size or coarse filesystem timestamps.
                if (not os.path.samestat(current, self._file) or current.st_size != self._length
                        or current.st_mtime_ns != self._file.st_mtime_ns):
                    raise OSError("SRT file changed outside this subtitle session.")
                stream.seek(self._length - len(self._tail))
                if stream.read(len(self._tail)) != self._tail:
                    raise OSError("SRT file changed outside this subtitle session.")
                try:
                    view = memoryview(cue)
                    while view:
                        written = stream.write(view)
                        if not written:
                            raise OSError("SRT write did not make progress.")
                        view = view[written:]
                    stream.flush()
                except OSError:
                    # Roll back a partial cue when the filesystem still allows
                    # it. Never alter a previously completed cue.
                    try:
                        stream.truncate(self._length)
                    except OSError:
                        pass
                    raise
            # Windows may defer the last-write timestamp until the handle closes.
            updated = self.path.stat()
            if not os.path.samestat(updated, self._file):
                raise OSError("SRT file changed outside this subtitle session.")
            self._file = updated
        except OSError:
            self._failed = True
            raise
        self._length += len(cue)
        self._tail = cue[-512:]
        self._cue_count += 1
        self._last_index = index
        return True


class CaptionArchive:
    """Paired source and bilingual SRT files with independent failure handling."""

    def __init__(self, directory: Path, on_failure: Callable[[bool], None],
                 *, on_invalid: Callable[[], None] | None = None, session_id: UUID | None = None) -> None:
        self.on_failure = on_failure
        self.on_invalid = on_invalid
        self.bilingual: SrtSession | None = None
        self.source: SrtSession | None = None
        try:
            self.bilingual = SrtSession.create(directory, session_id=session_id)
        except (OSError, RuntimeError, ValueError):
            on_failure(False)
        try:
            source_dir = directory / "russian"
            self.source = (
                SrtSession._create_file(source_dir, self.bilingual.path.name)
                if self.bilingual is not None else SrtSession.create(source_dir, session_id=session_id)
            )
        except (OSError, RuntimeError, ValueError):
            on_failure(True)

    def save(self, index: int, start: float | None, end: float | None,
             russian: str, chinese: str | None = None) -> bool:
        target = self.source if chinese is None else self.bilingual
        if target is None:
            return False
        try:
            return target.append(index, start, end, russian, chinese or "")
        except ValueError:
            # Validation happens before opening the file. Only this cue is bad.
            diagnostic_logger().warning("Skipped invalid SRT cue; segment=%d source_only=%s",
                                        index, chinese is None)
            if self.on_invalid is not None:
                self.on_invalid()
        except OSError:
            if chinese is None:
                self.source = None
            else:
                self.bilingual = None
            self.on_failure(chinese is None)
        return False
