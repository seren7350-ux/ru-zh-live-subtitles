import subprocess
import sys
import tomllib
import wave
from pathlib import Path
import pytest
from live_subtitles import cli


def test_python_module_help_and_version():
    metadata = tomllib.loads((Path(__file__).resolve().parents[1] / "pyproject.toml").read_text("utf8"))
    for option, text in (("--help", "verify-install"), ("--version", metadata["project"]["version"])):
        result = subprocess.run([sys.executable, "-m", "live_subtitles", option], capture_output=True, text=True)
        assert result.returncode == 0 and text in result.stdout


def test_replaced_backend_flags_are_rejected():
    with pytest.raises(SystemExit):
        cli.build_parser().parse_args(["live-overlay", "--asr-backend", "old"])


def test_no_arguments_open_live_overlay(monkeypatch):
    from live_subtitles.gui import app, single_instance
    from types import SimpleNamespace
    calls = []
    monkeypatch.setattr(app, "_live_overlay", lambda args: calls.append(args.command) or 0)
    monkeypatch.setattr(single_instance, "acquire_instance", lambda **_: SimpleNamespace(primary=True, close=lambda: None))
    assert cli.main([]) == 0
    assert calls == ["live-overlay"]


@pytest.mark.parametrize("damage", ["short", "empty", "header", "stereo"])
def test_broken_recordings_do_not_start_verification_or_publish_success(tmp_path, monkeypatch, damage):
    from live_subtitles.installed_assets import InstalledAssets

    path = tmp_path / "incomplete.wav"
    report = tmp_path / "result.json"
    with wave.open(str(path), "wb") as stream:
        stream.setparams((2 if damage == "stereo" else 1, 2, 16000, 0, "NONE", "not compressed"))
        stream.writeframes(b"" if damage == "empty" else b"12"*1024)
    if damage in ("short", "header"):
        with path.open("r+b") as file:
            file.truncate(4 if damage == "header" else path.stat().st_size - 1024)
    monkeypatch.setattr(InstalledAssets, "refresh", lambda *a, **kw: pytest.fail("loaded assets"))
    assert cli.main(["verify-install", "--audio", str(path), "--report", str(report)]) == 2
    assert not report.exists()
