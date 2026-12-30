"""Deterministic checks of the offline GUI input and its isolation boundaries."""
from __future__ import annotations

import io
from pathlib import Path
import struct

import numpy as np
import pytest

from live_subtitles.audio import replay
from live_subtitles.cli import build_parser
from live_subtitles.diagnostic_export import downloads_directory
from live_subtitles.gui import app
from live_subtitles.gui.process_controller import LiveWorkerConfig, _build_session
from live_subtitles.runtime_paths import user_data_directory, subtitle_directory


def wav(data: bytes, encoding=1, bits=16, rate=16_000):
    size = bits // 8
    fmt = struct.pack("<HHIIHH", encoding, 1, rate, rate * size, size, bits)
    chunks = (b"JUNK\x01\0\0\0A\0fmt " + struct.pack("<I", len(fmt)) + fmt +
              b"data" + struct.pack("<I", len(data)) + data)
    return b"RIFF" + struct.pack("<I", 4 + len(chunks)) + b"WAVE" + chunks


@pytest.mark.parametrize("kind", ["pcm16", "float32"])
def test_replay_paces_whole_blocks_and_pads_only_last(monkeypatch, tmp_path, kind):
    samples = np.linspace(-.75, .75, 700, dtype=np.float32)
    path = tmp_path / "test.wav"
    if kind == "pcm16":
        path.write_bytes(wav((samples * 32768).astype("<i2").tobytes()))
    else:
        path.write_bytes(wav(samples.astype("<f4").tobytes(), 3, 32))
    clock = [0.]
    monkeypatch.setattr(replay.time, "perf_counter", lambda: clock[0])
    monkeypatch.setattr(replay.time, "sleep", lambda delay: clock.__setitem__(0, clock[0] + delay))
    calls, stops = [], []
    source = replay.ReplayInput(path)
    assert source.query_devices()[0]["default_samplerate"] == 16_000
    source.check_input_settings()
    source.request_stop = stops.append
    stream = source.InputStream(callback=lambda x, n, start, status: calls.append((x, n)))
    stream.start()
    try:
        stream.pump(.02)
        assert not calls
        stream.pump(.02)
        assert len(calls) == 1 and not stops
        stream.pump(.032)
        assert stops == ["end of recording"]
        assert all(data.shape == (512, 1) and count == 512 for data, count in calls)
        actual = np.concatenate([data[:, 0] for data, _ in calls])
        np.testing.assert_allclose(actual[:700], samples, atol=1 / 32768)
        assert not actual[700:].any()
    finally:
        stream.stop()
        stream.close()
    assert stream.stream is None


@pytest.mark.parametrize("bad", [b"", b"x" * 40, wav(b""), wav(b"ab")[:-1], wav(b"abc"),
                                 wav(b"ab", rate=8000), wav(b"abcdefgh", 1, 32)])
def test_replay_rejects_unsupported_and_truncated_data(bad):
    with pytest.raises(ValueError):
        replay._header(io.BytesIO(bad))


def test_replay_never_queries_physical_inputs_or_replaces_settings(monkeypatch, tmp_path):
    from live_subtitles.gui import process_controller as process
    from types import SimpleNamespace
    source = tmp_path / "A B.wav"
    source.write_bytes(wav(b"\x00" * 2048))
    monkeypatch.setattr(app.Preferences, "load", lambda self: {"microphone_name": "private", "ui_language": "en"})
    monkeypatch.setattr(app, "MicrophoneSelectorModel", lambda *a: pytest.fail("queried microphone"))
    monkeypatch.setattr(process, "select_input_device", lambda *a: pytest.fail("queried microphone"))
    captured = {}
    fake = SimpleNamespace(last_result=None, last_summary=None)
    monkeypatch.setattr(app, "LiveProcessOverlayController", lambda cfg: captured.update(config=cfg) or fake)
    monkeypatch.setattr(app, "_log_live_exit_metrics", lambda *_: None)
    monkeypatch.setattr(app, "_run_gui", lambda s, c, args, **kw: captured.update(
        state=s, store=args.preferences, **kw) or 0)
    args = build_parser().parse_args(["live-overlay", "--replay", str(source), "--language", "ru",
                                      "--translation-device", "cpu", "--no-auto-start"])
    assert app._live_overlay(args) == 0
    assert captured["microphone_selector"] is None and captured["store"] is None
    assert captured["state"].ui_language == "ru" and captured["state"].translation_mode == "cpu"
    cfg = captured["config"]
    assert isinstance(cfg, LiveWorkerConfig) and cfg.replay == source
    monkeypatch.setattr(process, "UnifiedPipeline", lambda **kw: None)
    monkeypatch.setattr(process, "LiveTerminalSession", lambda **kw: SimpleNamespace(
        **kw, request_stop=lambda reason: None))
    session = _build_session(cfg, None, None, None)
    assert isinstance(session.sounddevice_module, replay.ReplayInput)
    assert session.sleeper == session.sounddevice_module.pump


def test_data_overrides_isolate_logs_subtitles_and_exports(tmp_path, monkeypatch):
    for env, resolver in (("RU_ZH_DATA", user_data_directory), ("RU_ZH_SUBTITLES", subtitle_directory),
                          ("RU_ZH_DOWNLOADS", downloads_directory)):
        directory = Path(tmp_path, env, "nested")
        monkeypatch.setenv(env, str(directory))
        assert resolver() == directory and not directory.exists()
