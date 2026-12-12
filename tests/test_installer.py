from pathlib import Path
import importlib
import json
import os
import struct
import tomllib
from zipfile import ZipFile
import pytest

ROOT = Path(__file__).resolve().parents[1]


def load_builder(monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "packaging"))
    return importlib.import_module("build_offline")


def test_offline_installer_has_one_entry_and_reuses_verified_packages():
    script = (ROOT/"packaging/offline.iss").read_text("utf8")
    assert "8773A11B-6B74-42AF-85AF-CAD43EB946CF" in script
    assert "SetupArchitecture=x64" in script
    assert "GetSHA256OfFile(Target)" in script and "GetSHA256OfFile(Archive)" in script
    assert "PrepareToInstall" in script and "ArchiveExtraction=full" in script
    assert "ru-zh-subtitles-console" not in script.split("[Files]")[1]
    assert set(ROOT.glob("start*.cmd")) == {ROOT/"start.cmd"}


def test_shell_icon_matches_ui_at_each_resolution(tmp_path, monkeypatch):
    from live_subtitles.gui.artwork import app_icon

    monkeypatch.syspath_prepend(str(ROOT / "packaging"))
    resources = importlib.import_module("windows_resources")
    icon = resources.write_icon(tmp_path / "subtitles.ico").read_bytes()
    reserved, kind, count = struct.unpack_from("<HHH", icon)
    assert (reserved, kind) == (0, 1)
    sizes = set()
    for index in range(count):
        width, height, _, _, planes, bpp, length, offset = struct.unpack_from(
            "<BBBBHHII", icon, 6 + 16 * index)
        size = width or 256
        assert width == height and planes == 1 and bpp == 32
        assert icon[offset:offset + length] == app_icon(size)
        sizes.add(size)
    assert {16, 20, 24, 32, 40, 48, 64, 128, 256} <= sizes


def test_dependency_boundary_keeps_release_owned_files_in_setup(monkeypatch):
    model_files = json.loads((ROOT / "packaging/assets-lock.json").read_text())["files"]
    component = load_builder(monkeypatch).component
    for name in ("ru-zh-subtitles.exe", "runtime/base_library.zip", "runtime/model-assets-setup.md",
                 "runtime/licenses/THIRD_PARTY_NOTICES.md", "runtime/licenses/WhisperLiveKit-LICENSE.txt",
                 "assets/asr/features.npz", "assets/asr/streaming.json", "assets/manifest.json",
                 "assets/terminology.json", "assets/llama/project-prompt.txt",
                 "runtime/new-project.dll", "runtime/live_subtitles/new.py"):
        assert component(name, model_files) is None
    cases = {"runtime/_tk_data/msgs/ru.msg": "python-cpu", "runtime/python311.dll": "python-cpu",
             "runtime/_ssl.pyd": "python-cpu", "runtime/onnxruntime/capi/onnxruntime.dll": "python-cpu",
             "assets/asr/v4_rnnt_640ms_stream_step.onnx": "gigaam-v4-fp32",
             "assets/mt/Hy-MT3-1.8B-Q8_0.gguf": "hy-mt3-q8_0", "assets/vad/silero_vad.onnx": "silero-vad",
             "assets/llama/llama-server.exe": "llama-cpu", "assets/licenses/Silero.txt": "silero-vad"}
    for name, group in cases.items():
        assert component(name, model_files) == group


def test_dependency_archives_ignore_source_timestamps_and_enumeration_order(tmp_path, monkeypatch):
    builder = load_builder(monkeypatch)
    first, second = tmp_path / "a", tmp_path / "b"
    first.write_bytes(b"first")
    second.write_bytes(b"second")
    files = {"assets/b": second, "assets/a": first}
    one, two = tmp_path / "one.zip", tmp_path / "two.zip"
    builder.write_archive(one, files)
    os.utime(first, (1_000_000_000, 1_000_000_000))
    builder.write_archive(two, dict(reversed(files.items())))
    assert builder.sha256(one) == builder.sha256(two)
    with ZipFile(one) as archive:
        assert archive.namelist() == ["assets/a", "assets/b"]
        assert archive.read("assets/a") == b"first"


def test_app_only_build_rejects_changed_dependency_before_publishing(tmp_path, monkeypatch):
    builder = load_builder(monkeypatch)
    dll = tmp_path / "python311.dll"
    dll.write_bytes(b"changed runtime")
    monkeypatch.setattr(builder, "inputs", lambda *_: {"runtime/python311.dll": dll})
    index = tmp_path / "dependencies.json"
    checksum = "0" * 64
    index.write_text(json.dumps({"python-cpu": {
        "name": f"deps-python-cpu-{checksum[:16]}.zip", "files_sha256": checksum,
        "sha256": checksum, "bytes": 100,
    }}))
    with pytest.raises(ValueError, match="python-cpu changed"):
        builder.build(tmp_path, tmp_path, tmp_path / "update", tmp_path / "iscc", index)
    assert not (tmp_path / "update").exists()


def test_locked_model_set_and_runtime_are_consistent(monkeypatch):
    from live_subtitles.installed_assets import REQUIRED_FILES

    load_builder(monkeypatch)
    binaries = importlib.import_module("stage_assets").LLAMA_BINARIES
    assert {"llama/" + name for name in binaries if name.endswith((".dll", ".exe"))} <= REQUIRED_FILES
    files = json.loads((ROOT/"packaging/assets-lock.json").read_text())["files"]
    assert set(files) <= REQUIRED_FILES
    assert [p for p in files if p.endswith(".gguf")] == ["mt/Hy-MT3-1.8B-Q8_0.gguf"]
    assert not any("raw_" in path for path in files)
    deps = tomllib.loads((ROOT/"pyproject.toml").read_text())["project"]["dependencies"]
    assert all(not d.startswith(("torch", "ctranslate2", "transformers")) for d in deps)
