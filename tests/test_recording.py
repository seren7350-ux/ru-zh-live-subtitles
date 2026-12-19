from __future__ import annotations

import wave
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from live_subtitles.audio import recording
from live_subtitles.audio.recording import RecordingError, list_input_devices, record_wav


class FakeSoundDevice:
    def __init__(self) -> None:
        self.default = SimpleNamespace(device=(1, -1))
        self.rec_calls: list[dict[str, object]] = []
        self.wait_calls = 0

    @staticmethod
    def query_devices() -> list[dict[str, object]]:
        return [
            {"name": "Output only", "max_input_channels": 0, "default_samplerate": 48_000.0},
            {"name": "麦克风 / Микрофон", "max_input_channels": 2, "default_samplerate": 48_000.0},
        ]

    def rec(self, frames: int, **kwargs: object) -> np.ndarray:
        self.rec_calls.append({"frames": frames, **kwargs})
        return np.array([[-2.0], [-0.5], [0.0], [0.5], [2.0]], dtype=np.float32)

    def wait(self) -> None:
        self.wait_calls += 1


@pytest.mark.parametrize("seconds", [0, -1, -0.1])
def test_record_rejects_non_positive_seconds(seconds: float, tmp_path: Path) -> None:
    with pytest.raises(RecordingError, match="greater than 0"):
        record_wav(tmp_path / "bad.wav", seconds=seconds, sd=FakeSoundDevice())


def test_record_rejects_more_than_thirty_seconds(tmp_path: Path) -> None:
    with pytest.raises(RecordingError, match="must not exceed 30"):
        record_wav(tmp_path / "bad.wav", seconds=30.01, sd=FakeSoundDevice())


@pytest.mark.parametrize("seconds", [float("nan"), float("inf"), 1e-12])
def test_invalid_capture_duration_never_opens_a_device(tmp_path, seconds):
    sd = FakeSoundDevice()
    with pytest.raises(RecordingError):
        record_wav(tmp_path / "bad.wav", seconds=seconds, sd=sd)
    assert not sd.rec_calls


@pytest.mark.parametrize("data", [[], [np.nan], [np.inf]])
def test_bad_recording_preserves_existing_file(tmp_path, data):
    sd = FakeSoundDevice()
    sd.rec = lambda *a, **kw: np.array(data, np.float32)
    target = tmp_path / "sample.wav"
    target.write_bytes(b"earlier recording")
    with pytest.raises(RecordingError):
        record_wav(target, sd=sd)
    assert target.read_bytes() == b"earlier recording"
    assert list(tmp_path.iterdir()) == [target]


def test_device_list_filters_output_devices_and_marks_default() -> None:
    devices = list_input_devices(FakeSoundDevice())
    assert len(devices) == 1
    assert devices[0].index == 1
    assert devices[0].is_default
    assert devices[0].name == "麦克风 / Микрофон"


def test_idle_refresh_rebuilds_cached_table_and_retries_failed_initialization(monkeypatch) -> None:
    class CachedPortAudio:
        _initialized = 1
        default = SimpleNamespace(device=(0, -1))
        cached = ["Realtek"]
        connected = ["HyperX", "Realtek"]
        fail = True

        def _terminate(self):
            assert self._initialized == 1
            self._initialized = 0

        def _initialize(self):
            assert self._initialized == 0
            if self.fail:
                raise RuntimeError("USB enumeration in progress")
            self._initialized = 1
            self.cached = self.connected.copy()

        def query_devices(self):
            assert self._initialized == 1
            return [dict(name=name, max_input_channels=1, default_samplerate=48000)
                    for name in self.cached]

    backend = CachedPortAudio()
    monkeypatch.setattr(recording, "_sounddevice", lambda: backend)
    assert [d.name for d in list_input_devices()] == ["Realtek"]
    with pytest.raises(recording.AudioDeviceError, match="enumeration in progress"):
        recording.refresh_idle_input_devices()
    backend.fail = False
    current = recording.refresh_idle_input_devices()
    assert [d.name for d in current] == ["HyperX", "Realtek"]
    assert current[0].is_default


def test_record_writes_pcm16_mono_wav(tmp_path: Path) -> None:
    fake = FakeSoundDevice()
    output = tmp_path / "nested" / "sample.wav"
    result = record_wav(output, seconds=0.5, sample_rate=16_000, sd=fake)

    assert result.path == output.resolve()
    assert result.frames == 5
    assert result.size_bytes == 44 + (5 * 2)
    assert fake.wait_calls == 1
    assert fake.rec_calls[0]["dtype"] == "float32"
    assert fake.rec_calls[0]["channels"] == 1
    with wave.open(str(output), "rb") as wav_file:
        assert wav_file.getnchannels() == 1
        assert wav_file.getsampwidth() == 2
        assert wav_file.getframerate() == 16_000
        assert wav_file.getnframes() == 5
