import os
import shutil
import subprocess
import sys
import time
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


@pytest.mark.skipif(os.name != "nt", reason="Windows batch launcher")
def test_start_cmd_checks_native_executable_and_preserves_paths_and_arguments(tmp_path):
    project = tmp_path / "subtitle folder"
    project.mkdir()
    launcher = project / "start.cmd"
    shutil.copyfile(Path(__file__).resolve().parents[1] / "start.cmd", launcher)
    command = [os.environ["COMSPEC"], "/d", "/c", "call", str(launcher), "overlay-demo", "test value"]
    missing = subprocess.run(command, cwd=tmp_path, capture_output=True, timeout=10)
    assert missing.returncode == 1 and b"ru-zh-subtitles.exe" in missing.stderr
    # A tiny native stand-in lets this launcher test run without any models or a microphone.
    source = project / "echo.rs"
    source.write_text(
        'fn main(){let args=std::env::args().skip(1).collect::<Vec<_>>();'
        'std::fs::write("args.tmp",args.join("|")).unwrap();'
        'std::fs::rename("args.tmp","args.txt").unwrap();}', encoding="utf8")
    executable = project / "dist/native/ru-zh-subtitles/ru-zh-subtitles.exe"
    executable.parent.mkdir(parents=True)
    subprocess.run(["rustc", str(source), "-o", str(executable)], cwd=project, check=True, timeout=60)
    subprocess.run(command, cwd=tmp_path, check=True, timeout=10)
    actual = project / "args.txt"
    deadline = time.monotonic() + 8
    while not actual.exists() and time.monotonic() < deadline:
        time.sleep(.02)
    assert actual.read_text(encoding="utf8") == "overlay-demo|test value"


def test_replaced_backend_flags_are_rejected():
    with pytest.raises(SystemExit):
        cli.build_parser().parse_args(["live-overlay", "--asr-backend", "old"])


@pytest.mark.parametrize("command,option", [
    ("live-overlay", "--opac"), ("overlay-demo", "--text-opac"), ("verify-install", "--rep")])
def test_explicit_options_cannot_be_abbreviated(command, option):
    with pytest.raises(SystemExit):
        cli.build_parser().parse_args([command, option, "0.3"])


def test_missing_report_folder_rejected_before_hashing(tmp_path, monkeypatch):
    from live_subtitles.installed_assets import InstalledAssets

    monkeypatch.setattr(InstalledAssets, "refresh", lambda *a, **kw: pytest.fail("hashed assets"))
    assert cli.main(["verify-install", "--report", str(tmp_path / "missing/report.json")]) == 2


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
