from pathlib import Path
import importlib
import json
import os
import re
import struct
import sys
import tomllib
import uuid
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
    assert "GetSHA256OfFile(Path)" in script
    assert "FileMatches(Target," in script and "FileMatches(Archive," in script
    assert "GetSpaceOnDisk64" in script and "InstallBytes + StageBytes" in script
    assert script.index("CheckSpace(TempDir") < script.index("ExtractionPage.Extract")
    assert "PrepareToInstall" in script and "ArchiveExtraction=full" in script
    assert "ru-zh-subtitles-console" not in script.split("[Files]")[1]
    assert set(ROOT.glob("start*.cmd")) == {ROOT/"start.cmd"}


def test_version_and_download_links_match_both_languages():
    from live_subtitles import __version__

    project = tomllib.loads((ROOT / "pyproject.toml").read_text("utf8"))["project"]
    assert project["version"] == __version__
    exe = f"RuZhSubtitles-{__version__}-Setup-x64.exe"
    readme = (ROOT / "README.md").read_text("utf8")
    links = re.findall(r"\((https://[^)]+/releases/download/[^)]+-Setup-x64.exe)\)", readme)
    expected = f"https://github.com/seren7350-ux/ru-zh-live-subtitles/releases/download/v{__version__}/{exe}"
    assert links == [expected, expected]
    assert (ROOT / "docs/model-assets-setup.md").read_text("utf8").count(exe) == 3
    assert (ROOT / "docs/development.md").read_text("utf8").startswith(f"# {__version__} ")


def test_packaging_declares_optional_frozen_dependencies():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text("utf8"))["project"]
    deps = project["optional-dependencies"]["packaging"]
    assert {"pyinstaller", "typing_extensions", "pyyaml"} <= {d.partition("==")[0].lower() for d in deps}


@pytest.mark.skipif(os.name != "nt", reason="Windows kernel objects")
def test_frozen_process_mutex_survives_until_last_process_handle_closes(monkeypatch):
    import ctypes
    from ctypes import wintypes

    monkeypatch.syspath_prepend(str(ROOT / "packaging"))
    entry = importlib.import_module("entrypoint")
    script = (ROOT / "packaging/offline.iss").read_text("utf8")
    assert f"AppMutex={entry.APP_MUTEX}" in script.splitlines()
    monkeypatch.setattr(entry, "APP_MUTEX", entry.APP_MUTEX + "." + uuid.uuid4().hex)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenMutexW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
    kernel.OpenMutexW.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]

    def running():
        handle = kernel.OpenMutexW(0x00100000, False, entry.APP_MUTEX)  # SYNCHRONIZE
        if handle:
            kernel.CloseHandle(handle)
        return bool(handle)

    assert not running()
    with entry.running_application():
        with entry.running_application():
            assert running()
        assert running()
    assert not running()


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


@pytest.fixture
def stage_source(tmp_path, monkeypatch):
    load_builder(monkeypatch)
    stage = importlib.import_module("stage_assets")
    asr, mt, vad = (tmp_path / name for name in ("asr", "mt", "vad"))
    for folder in (asr, mt, vad):
        folder.mkdir()
    for path in (asr/"LICENSE", asr/"LICENSE-APACHE-2.0", asr/"NOTICE", mt/"LICENSE.txt",
                 vad/"LICENSE", tmp_path/"llama.txt", mt/"model.gguf"):
        path.write_bytes(b"source")
    cpu, gpu = tmp_path / "llama.zip", tmp_path / "vulkan.zip"
    with ZipFile(cpu, "w") as archive:
        for name in sorted(stage.LLAMA_BINARIES | {"ggml-cpu-x64.dll"}):
            archive.writestr("upstream/" + name, b"binary")
    with ZipFile(gpu, "w") as archive:
        archive.writestr("upstream/ggml-vulkan.dll", b"source")
    fingerprint = stage.digest(mt / "model.gguf")
    lock = {"files": {"mt/model.gguf": [6, fingerprint]}, "llama_archive_sha256": stage.digest(cpu),
            "vulkan_archive_sha256": stage.digest(gpu), "vulkan_backend_sha256": fingerprint}
    monkeypatch.setattr(stage, "_asset_lock", lambda: lock)
    dest = tmp_path / "out" / "assets"
    monkeypatch.setattr(sys, "argv", ["stage_assets", str(asr), str(mt), str(vad), str(cpu),
                                      str(tmp_path / "llama.txt"), str(dest), "--vulkan-zip", str(gpu)])
    return stage, lock, dest


@pytest.mark.parametrize("bad_hash", ["vulkan_archive_sha256", "vulkan_backend_sha256"])
def test_invalid_backend_stops_before_model_copy(stage_source, monkeypatch, bad_hash):
    stage, lock, dest = stage_source
    lock[bad_hash] = "0" * 64
    monkeypatch.setattr(stage.shutil, "copyfile", lambda *args: pytest.fail("copied a model"))
    with pytest.raises(ValueError, match="Vulkan"):
        stage.main()
    assert not list(dest.parent.iterdir())


def test_staging_failure_leaves_no_partial_assets_and_can_retry(stage_source):
    stage, lock, dest = stage_source
    checksum = lock["files"]["mt/model.gguf"][1]
    lock["files"]["mt/model.gguf"][1] = "0" * 64
    with pytest.raises(ValueError, match="fingerprint"):
        stage.main()
    assert not list(dest.parent.iterdir())
    lock["files"]["mt/model.gguf"][1] = checksum
    stage.main()
    entries = json.loads((dest / "manifest.json").read_text("utf8"))["files"]
    assert all(stage.digest(dest / e["path"]) == e["sha256"] for e in entries)
    assert (dest.parent / "accelerators/ggml-vulkan.dll").read_bytes() == b"source"
    assert not (dest / "llama/ggml-vulkan.dll").exists()
    with pytest.raises(SystemExit):
        stage.main()


def test_failed_final_directory_rename_rolls_back_only_new_backend(stage_source, monkeypatch):
    stage, _, dest = stage_source
    keep = dest.parent / "accelerators/keep.txt"
    keep.parent.mkdir(parents=True)
    keep.write_bytes(b"keep")
    rename = Path.rename

    def fail_final(path, target):
        if target == dest:
            raise PermissionError("busy")
        return rename(path, target)

    monkeypatch.setattr(Path, "rename", fail_final)
    with pytest.raises(PermissionError, match="busy"):
        stage.main()
    assert not dest.exists()
    assert list(keep.parent.iterdir()) == [keep] and keep.read_bytes() == b"keep"
    assert not list(dest.parent.glob(".stage-*"))


def test_restage_reuses_verified_weights_and_replaces_only_owned_resource(stage_source, monkeypatch):
    from live_subtitles import installed_assets

    stage, _, dest = stage_source
    stage.main()
    old = json.loads((dest / "manifest.json").read_text("utf8"))
    # Simulate the old distribution's flat mathematics glossary.
    original = dest / "terminology.json"
    original.write_bytes(b'{"x":"y"}')
    entry = next(e for e in old["files"] if e["path"] == original.name)
    entry.update(bytes=original.stat().st_size, sha256=stage.digest(original))
    (dest / "manifest.json").write_text(json.dumps(old), encoding="utf8")
    monkeypatch.setattr(installed_assets, "REQUIRED_FILES", {"mt/model.gguf", "terminology.json"})
    restage = importlib.import_module("restage_classroom").restage
    location = dest.parent.parent / "classroom"
    with pytest.raises(ValueError, match="new directory"):
        restage(dest, dest)
    target = restage(dest, location)
    assert original.read_bytes() == b'{"x":"y"}'
    assert (target / original.name).read_bytes() == (ROOT / "resources/terminology.json").read_bytes()
    assert (location / "accelerators/ggml-vulkan.dll").read_bytes() == b"source"
    assert installed_assets.InstalledAssets(target).refresh(verify=True).ready
    assert not (target / "mt/model.gguf").samefile(dest / "mt/model.gguf")
    (target / original.name).write_bytes(b"x" * (target / original.name).stat().st_size)
    assert not installed_assets.InstalledAssets(target).refresh(verify=True).ready
    with pytest.raises(ValueError, match="manifest"):
        restage(target, location.parent / "invalid")
