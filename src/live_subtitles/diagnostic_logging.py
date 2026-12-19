"""Small, privacy-conscious rotating diagnostics for the windowed executable."""

from __future__ import annotations

import copy
import io
import json
import logging
import os
import re
import tempfile
from collections.abc import Iterable
from functools import lru_cache
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import TextIO, cast

from .runtime_paths import log_directory, user_data_directory

LOGGER_NAME = "live_subtitles"
LOG_FILENAME = "application.log"
MAX_LOG_BYTES = 1024 * 1024
LOG_BACKUP_COUNT = 2  # current file plus two backups = at most three files


class NullTextStream(io.TextIOBase):
    """A text sink suitable for libraries that expect a console-like object."""

    encoding = "utf-8"

    def writable(self) -> bool:
        return True

    def write(self, text: str) -> int:
        return len(text)

    def flush(self) -> None:
        return None


def safe_text_stream(stream: TextIO | None) -> TextIO:
    """Return *stream* or a harmless sink when a windowed process has no console."""

    return stream if stream is not None else cast(TextIO, NullTextStream())


def _normalize_newlines(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _text_variants(text: str) -> set[str]:
    """Include the common escaped forms used in exception messages."""

    forms = {text}
    if "\n" in text or "\r" in text:
        # Escaped line breaks in repr/JSON survive normalization of the message.
        normalized = _normalize_newlines(text)
        forms.update((normalized, normalized.replace("\n", "\r\n"), normalized.replace("\n", "\r")))
    variants = set(forms)
    for form in forms:
        variants.update((
            repr(form)[1:-1],
            ascii(form)[1:-1],
            json.dumps(form, ensure_ascii=False)[1:-1],
            json.dumps(form, ensure_ascii=True)[1:-1],
        ))
    # repr() chooses its delimiter. Other libraries always escape apostrophes.
    return variants | {variant.replace("'", "\\'") for variant in variants if "'" in variant}


def _short_path(path: Path) -> str:
    if os.name != "nt":
        return ""
    import ctypes
    from ctypes import wintypes
    get_short = ctypes.WinDLL("kernel32").GetShortPathNameW
    get_short.argtypes = (wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD)
    get_short.restype = wintypes.DWORD
    buffer = ctypes.create_unicode_buffer(32768)
    size = get_short(str(path), buffer, len(buffer))
    return buffer.value if 0 < size < len(buffer) else ""


@lru_cache(maxsize=8)
def _path_pattern(*roots: Path) -> str:
    names = set()
    for path in roots:
        names.add(str(path))
        try:
            names.update((str(path.resolve()), _short_path(path)))
        except (OSError, RuntimeError, ValueError):
            pass
    variants = set()
    for name in names:
        if name and name != Path(name).anchor and name != ".":
            variants.update(_text_variants(name))
            variants.update(_text_variants(name.replace("\\", "/")))
    return "|".join(map(re.escape, sorted(variants, key=len, reverse=True)))


def sanitize_diagnostic_text(
    value: object,
    *,
    preserve_newlines: bool = False,
    sensitive_text: Iterable[str] = (),
) -> str:
    """Redact tokens and user-specific roots from infrastructure diagnostics."""

    text = _normalize_newlines(str(value))
    # Match the original text once. A later one-letter caption must not match
    # inside an earlier replacement, or break a path/token before we redact it.
    data = user_data_directory()
    paths = _path_pattern(Path.home(), Path(tempfile.gettempdir()), data, data.parent)
    patterns = [
        r"(?P<marker><redacted-(?:path|caption|token)>)",
        r"(?P<bearer>(?i:\bBearer\s+[A-Za-z0-9._~+/=-]+))",
        r"(?P<huggingface>\bhf_[A-Za-z0-9]{8,}\b)",
    ]
    if paths:
        patterns.append(f"(?P<path>(?i:{paths}))")
    secrets = set()
    for variable in ("HF_TOKEN", "HUGGING_FACE_HUB_TOKEN", "LLAMA_API_KEY"):
        token = os.environ.get(variable)
        if token:
            secrets.update(_text_variants(token))
    if secrets:
        patterns.append("(?P<token>" + "|".join(map(re.escape, sorted(secrets, key=len, reverse=True))) + ")")
    variants: set[str] = set()
    for sensitive in sensitive_text:
        if sensitive:
            variants.update(v for v in _text_variants(sensitive) if v in text)
    if variants:
        patterns.append("(?P<caption>" + "|".join(map(re.escape, sorted(variants, key=len, reverse=True))) + ")")

    def replace(match: re.Match[str]) -> str:
        if match.lastgroup == "marker":
            return match.group()
        if match.lastgroup == "bearer":
            return "Bearer <redacted-token>"
        if match.lastgroup == "huggingface":
            return "<redacted-token>"
        return f"<redacted-{match.lastgroup}>"

    text = re.sub("|".join(patterns), replace, text)
    if not preserve_newlines:
        text = text.replace("\n", " ")
    text = text.strip()
    return text or "No diagnostic detail."


class _PrivacyFormatter(logging.Formatter):
    """Sanitize the entire rendered exception chain, without capturing locals."""

    def __init__(self, session_id: str | None) -> None:
        super().__init__(
            "%(asctime)s %(levelname)s %(name)s pid=%(process)d "
            "thread=%(threadName)s session=%(session_id)s %(message)s"
        )
        self.session_id = sanitize_diagnostic_text(session_id) if session_id else "-"

    def format(self, record: logging.LogRecord) -> str:
        # Formatter caches exc_text on the record; use a copy so the diagnostic
        # handler neither exposes raw cached text nor changes other handlers.
        safe_record = copy.copy(record)
        safe_record.session_id = self.session_id
        safe_record.exc_text = None
        sensitive = getattr(record, "sensitive_text", ())
        return sanitize_diagnostic_text(
            super().format(safe_record),
            preserve_newlines=True,
            sensitive_text=sensitive,
        )


class _PrivateFileHandler(RotatingFileHandler):
    _ru_zh_handler = True
    failures = 0

    def handleError(self, record: logging.LogRecord) -> None:
        # The default error handler prints the unformatted message and args
        # to stderr, bypassing caption redaction when a write or rotation fails.
        self.failures += 1


def diagnostic_write_failures() -> int | None:
    """Return a counter for the active file, or None when logging is unavailable."""
    return next((h.failures for h in diagnostic_logger().handlers if isinstance(h, _PrivateFileHandler)), None)


def launcher_error_logger() -> logging.Logger:
    """Record a launch failure without competing with the elected GUI for its file."""
    if diagnostic_write_failures() is None:
        return configure_diagnostic_logging(filename=f"launcher-{os.getpid()}.log")
    return diagnostic_logger()


def configure_diagnostic_logging(
    *, filename: str = LOG_FILENAME, session_id: str | None = None
) -> logging.Logger:
    """Configure one bounded log per process; workers supply their own filename.

    Repeating the same destination is idempotent.  A caller can update session
    context without creating duplicate handlers.  Exception records retain
    their full chain and stack frames, with paths, tokens and explicitly known
    caption text redacted after formatting.
    """

    if (
        not filename
        or Path(filename).name != filename
        or any(character in filename for character in "/\\:")
        or filename in {".", ".."}
    ):
        raise ValueError("Diagnostic log filename must be a plain filename.")

    logger = logging.getLogger(LOGGER_NAME)
    logger.setLevel(logging.INFO)
    logger.propagate = False
    try:
        _configure_file(logger, filename, session_id)
    except (OSError, RuntimeError):
        # A blocked log directory must not prevent either process from starting.
        return diagnostic_logger()
    return logger


def _configure_file(logger: logging.Logger, filename: str, session_id: str | None) -> None:
    destination = log_directory()
    destination.mkdir(parents=True, exist_ok=True)
    log_path = (destination / filename).resolve()
    for existing in tuple(logger.handlers):
        if not isinstance(existing, _PrivateFileHandler):
            continue
        if Path(existing.baseFilename) == log_path:
            if session_id is not None:
                existing.setFormatter(_PrivacyFormatter(session_id))
            return
        logger.removeHandler(existing)
        existing.close()
    handler = _PrivateFileHandler(
        log_path,
        maxBytes=MAX_LOG_BYTES,
        backupCount=LOG_BACKUP_COUNT,
        encoding="utf-8",
    )
    handler.setLevel(logging.INFO)
    handler.setFormatter(_PrivacyFormatter(session_id))
    logger.addHandler(handler)


def diagnostic_logger() -> logging.Logger:
    """Return the application logger without implicitly creating a file."""

    logger = logging.getLogger(LOGGER_NAME)
    if not logger.handlers:
        # Keep CLI errors concise when file logging has not been enabled; in
        # particular, do not let logging.lastResort print a second traceback.
        logger.addHandler(logging.NullHandler())
    return logger
