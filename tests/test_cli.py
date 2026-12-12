import subprocess
import sys
import tomllib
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
