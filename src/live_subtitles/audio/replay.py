"""Stream a 16 kHz mono WAV through the same callback as a live recording."""
from __future__ import annotations

from pathlib import Path
import struct
import time
from types import SimpleNamespace
from typing import Any, BinaryIO, Callable

import numpy as np

from ..realtime.metrics import AUDIO_SAMPLE_RATE as RATE, BLOCK_SAMPLES as BLOCK


def _header(stream: BinaryIO) -> tuple[int, int]:
    stream.seek(0, 2)
    length = stream.tell()
    stream.seek(0)
    head = stream.read(12)
    if len(head) != 12 or head[:4] != b"RIFF" or head[8:] != b"WAVE":
        raise ValueError("Expected a WAV recording.")
    end = struct.unpack_from("<I", head, 4)[0] + 8
    if end > length:
        raise ValueError("Truncated WAV recording.")
    size = 0
    while stream.tell() + 8 <= end:
        tag, n = struct.unpack("<4sI", stream.read(8))
        pos = stream.tell()
        if pos + n > end:
            raise ValueError("Truncated WAV chunk.")
        if tag == b"fmt " and n >= 16:
            fmt = stream.read(min(n, 40))
            encoding, channels, rate, _, align, bits = struct.unpack_from("<HHIIHH", fmt)
            if encoding == 0xfffe and len(fmt) == 40 and fmt[26:] == bytes.fromhex("000000001000800000aa00389b71"):
                encoding = struct.unpack_from("<H", fmt, 24)[0]
            if (encoding, bits) not in ((1, 16), (3, 32)) or channels != 1 or rate != RATE or align != bits // 8:
                raise ValueError("Replay requires mono 16 kHz PCM16 or float32 WAV.")
            size = align
        elif tag == b"data":
            if not size or not n or n % size:
                raise ValueError("Invalid WAV sample data.")
            return size, n
        stream.seek(pos + n + (n & 1))
    raise ValueError("Missing WAV audio.")


class ReplayInput:
    """The session owner pumps blocks at wall-clock speed, without opening PortAudio."""

    default = SimpleNamespace(device=(0, -1))

    def __init__(self, path: Path) -> None:
        self.path = path
        self.request_stop: Callable[[str], None]
        self.callback: Callable[..., None]
        self.stream: BinaryIO | None = None

    def query_devices(self) -> list[dict[str, Any]]:
        return [dict(name="WAV", max_input_channels=1, default_samplerate=RATE)]

    def check_input_settings(self, **_settings: Any) -> None:
        with self.path.open("rb") as stream:
            _header(stream)

    def InputStream(self, *, callback: Callable[..., None], **_settings: Any) -> ReplayInput:
        self.callback = callback
        return self

    def start(self) -> None:
        self.stream = self.path.open("rb")
        self.size, self.remaining = _header(self.stream)
        self.due = time.perf_counter() + BLOCK / RATE

    def pump(self, interval: float) -> None:
        if self.stream is None:
            return
        time.sleep(max(0., min(interval, self.due - time.perf_counter())))
        if time.perf_counter() < self.due:
            return
        count = min(self.remaining, BLOCK * self.size)
        data = self.stream.read(count)
        if len(data) != count:
            raise ValueError("WAV recording ended unexpectedly.")
        samples = np.frombuffer(data, "<f4" if self.size == 4 else "<i2")
        if self.size == 2:
            samples = samples.astype(np.float32) / 32768.
        if samples.size < BLOCK:
            samples = np.pad(samples, (0, BLOCK - samples.size))
        self.callback(samples.reshape(-1, 1), BLOCK, None, None)
        self.due += BLOCK / RATE
        self.remaining -= count
        if not self.remaining:
            self.request_stop("end of recording")

    def stop(self) -> None:
        self.close()

    def close(self) -> None:
        if self.stream is not None:
            self.stream.close()
            self.stream = None
