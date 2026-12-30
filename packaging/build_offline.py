"""Build a small Inno application installer and reusable Windows offline dependencies."""
from __future__ import annotations

import argparse
from contextlib import nullcontext
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import tomllib
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo
from stage_assets import TERMINOLOGY, digest as sha256, is_llama_runtime_file, publish_new
from windows_resources import write_icon

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
COMPONENTS = ("python-cpu", "gigaam-v4-fp32", "hy-mt3-q8_0", "silero-vad", "llama-cpu")
ASSET_LICENSES = {"GigaAM-model.txt": "gigaam-v4-fp32", "GigaAM-export-Apache.txt": "gigaam-v4-fp32",
                  "GigaAM-NOTICE.txt": "gigaam-v4-fp32", "Hy-MT3.txt": "hy-mt3-q8_0",
                  "Silero.txt": "silero-vad", "llama.cpp.txt": "llama-cpu"}
NATIVE_DIRS = {"google", "numpy", "numpy.libs", "onnxruntime", "sentencepiece", "yaml",
               "tcl8", "_tcl_data", "_tk_data", "_sounddevice_data"}
RUNTIME_LICENSES = {"PortAudio", "PyInstaller", "PyYAML", "Python", "Tk", "cffi", "numpy",
                    "onnxruntime", "packaging", "protobuf", "pycparser", "sounddevice", "typing_extensions"}
NATIVE_DLL = re.compile(r"(api-ms-win-[\w-]+|python3\d*|msvcp140(_1)?|vcruntime140(_1)?|"
                        r"lib(crypto-3|ffi-8|ssl-3)|ucrtbase|tcl86t|tk86t)\.dll", re.I)


def component(relative: str, model_files: dict) -> str | None:
    """Only known upstream inputs go in dependencies. New application data stays in Setup."""
    p = PurePosixPath(relative)
    if p.parts[0] == "assets":
        key = p.relative_to("assets").as_posix()
        if p.parent.as_posix() == "assets/licenses":
            return ASSET_LICENSES.get(p.name)
        if p.parent.as_posix() == "assets/llama" and is_llama_runtime_file(p.name):
            return "llama-cpu"
        if key in model_files and p.suffix in {".onnx", ".model", ".gguf"}:
            return {"asr": "gigaam-v4-fp32", "mt": "hy-mt3-q8_0", "vad": "silero-vad"}[p.parts[1]]
    if p.parts[0] != "runtime" or len(p.parts) < 2:
        return None
    top = p.parts[1]
    if top == "licenses" and len(p.parts) >= 4:
        if p.parts[2] == "llama.cpp":
            return "llama-cpu"
        if p.parts[2] in RUNTIME_LICENSES:
            return "python-cpu"
    if top in NATIVE_DIRS or re.fullmatch(r"numpy-[\d.]+\.dist-info", top):
        return "python-cpu"
    if len(p.parts) == 2:
        if NATIVE_DLL.fullmatch(p.name):
            return "python-cpu"
        module = p.name.partition(".")[0]
        if p.suffix == ".pyd" and (module in sys.stdlib_module_names or module == "_cffi_backend"):
            return "python-cpu"
    return None


def inputs(dist: Path, assets: Path) -> dict[str, Path]:
    (dist / "ru-zh-subtitles.exe").resolve(strict=True)
    (dist / "runtime/base_library.zip").resolve(strict=True)
    files = {}
    for top in dist.iterdir():
        if top.name == "assets":  # Already staged and checked separately below.
            continue
        if re.fullmatch(r"unins\d+\.(exe|dat|msg)", top.name, re.I):
            raise ValueError("Use a clean PyInstaller distribution.")
        for path in (top.rglob("*") if top.is_dir() else (top,)):
            if path.is_file():
                files[path.relative_to(dist).as_posix()] = path
    files["runtime/model-assets-setup.md"] = ROOT / "docs/model-assets-setup.md"
    files["runtime/licenses/THIRD_PARTY_NOTICES.md"] = ROOT / "THIRD_PARTY_NOTICES.md"
    for path in (HERE / "notices").glob("llama-*-LICENSE.txt"):
        files["runtime/licenses/llama.cpp/" + path.name] = path

    manifest = json.loads((assets / "manifest.json").read_text("utf8"))
    entries = {entry["path"]: entry for entry in manifest["files"]}
    staged = {p.relative_to(assets).as_posix(): p for p in assets.rglob("*") if p.is_file()}
    if manifest["format"] != 1 or len(entries) != len(manifest["files"]) or staged.keys() != entries.keys() | {"manifest.json"}:
        raise ValueError("Staged assets differ from their manifest; run stage_assets.py.")
    lock = json.loads((HERE / "assets-lock.json").read_text("utf8"))
    locked = lock["files"]
    for key, (size, digest) in locked.items():
        if (entries[key]["bytes"], entries[key]["sha256"]) != (size, digest):
            raise ValueError(f"Staged model differs from the pinned source: {key}")
    for key, entry in entries.items():
        path = staged[key]
        if path.stat().st_size != entry["bytes"] or sha256(path) != entry["sha256"]:
            raise ValueError(f"Damaged staged asset: {key}")
    if sha256(TERMINOLOGY) != entries["terminology.json"]["sha256"]:
        raise ValueError("Restage assets to include the current glossary.")
    files.update({"assets/" + key: path for key, path in staged.items()})
    backend = assets.parent / "accelerators/ggml-vulkan.dll"
    if backend.is_file():
        if sha256(backend) != lock["vulkan_backend_sha256"]:
            raise ValueError("Unrecognized llama.cpp Vulkan backend.")
        files["accelerators/ggml-vulkan.dll"] = backend
    return files


def file_manifest(files: dict[str, Path]) -> str:
    return "".join(f"{sha256(path)}|{relative}\n" for relative, path in sorted(files.items()))


def write_archive(target: Path, files: dict[str, Path]) -> None:
    # A fixed member order, timestamp and metadata make the ZIP independent of checkout times.
    with ZipFile(target, "x", compression=ZIP_DEFLATED) as archive:
        for relative, path in sorted(files.items()):
            member = ZipInfo(relative)
            member.create_system = 0
            member.external_attr = 0x20
            member.compress_type = ZIP_DEFLATED
            member.file_size = path.stat().st_size
            with path.open("rb") as source, archive.open(member, "w") as dest:
                shutil.copyfileobj(source, dest, 1024 * 1024)


def inno(value: str) -> str:
    return '"' + value.replace('"', '""').replace("{", "{{") + '"'


def build(dist: Path, assets: Path, output: Path, iscc: Path, reuse: Path | None, *,
          work_dir: Path | None = None) -> None:
    files = inputs(dist.resolve(strict=True), assets.resolve(strict=True))
    model_files = json.loads((HERE / "assets-lock.json").read_text("utf8"))["files"]
    groups: dict[str, dict[str, Path]] = {key: {} for key in COMPONENTS}
    app: dict[str, Path] = {}
    for name, path in files.items():
        group = component(name, model_files)
        (groups[group] if group else app)[name] = path
    version = tomllib.loads((ROOT / "pyproject.toml").read_text("utf8"))["project"]["version"]
    old = json.loads(reuse.read_text("utf8")) if reuse is not None else None
    output = output.resolve()
    if output.exists():
        raise FileExistsError(f"Select a new output directory: {output}")
    output.parent.mkdir(parents=True, exist_ok=True)
    # Publish by a same-volume rename only after every package and the installer are complete.
    if work_dir is not None:
        work_dir = work_dir.resolve()
        if (work_dir.drive != output.drive or work_dir.is_relative_to(output)
                or any(work_dir.is_relative_to(p.resolve()) for p in (dist, assets))):
            raise ValueError("Select a separate build directory on the output volume.")
        work_dir.mkdir(parents=True)
    workspace = (nullcontext(work_dir) if work_dir is not None
                 else TemporaryDirectory(dir=output.parent, prefix=".split-build-"))
    with workspace as scratch:
        work = Path(scratch)
        delivery = work / "delivery"
        delivery.mkdir()
        packages = {}
        metadata = []
        for group, members in groups.items():
            if not members:
                raise ValueError(f"Missing inputs for {group}")
            listing = file_manifest(members)
            signature = hashlib.sha256(listing.encode("utf8")).hexdigest()
            if old is None:
                print(f"Building {group}", flush=True)
                archive = work / f"{group}.zip"
                write_archive(archive, members)
                size, checksum = archive.stat().st_size, sha256(archive)
                name = f"deps-{group}-{checksum[:16]}.zip"
                if size >= 2_000_000_000:
                    raise ValueError(f"Component exceeds the attachment size limit: {name}")
                archive.rename(delivery / name)
            else:
                record = old[group]
                size, checksum = record["bytes"], record["sha256"]
                name = f"deps-{group}-{checksum[:16]}.zip"
                if (record["files_sha256"], record["name"]) != (signature, name):
                    raise ValueError(f"{group} changed; build a new dependency set.")
                if not re.fullmatch(r"[0-9a-f]{64}", checksum) or not 0 < size < 2_000_000_000:
                    raise ValueError(f"Invalid package index for {group}")
            packages[group] = dict(name=name, files_sha256=signature, bytes=size, sha256=checksum)
            extracted = sum(path.stat().st_size for path in members.values())
            metadata.append(f"@{name}|{checksum}|{extracted}\n{listing}")
        (work / "dependencies.txt").write_text("".join(metadata), encoding="utf-8-sig")
        guide = app.get("runtime/model-assets-setup.md")
        if guide:
            _, marker, python_guide = guide.read_text("utf8").partition("<!-- python-desktop -->")
            if not marker or not python_guide.strip():
                raise ValueError("Missing Python setup instructions")
            bundled = work / "model-assets-setup.md"
            bundled.write_text(python_guide.strip() + "\n", encoding="utf-8-sig")
            app["runtime/model-assets-setup.md"] = bundled
        # The app manifest and glossary are release-owned even when they refer to stable weights.
        directives = [
            f'Source: "{{tmp}}\\component-{i}\\*"; DestDir: "{{app}}"; Flags: external ignoreversion '
            f'recursesubdirs createallsubdirs; Check: NeedsPackage({i})'
            for i in range(len(groups))
        ]
        for key, path in sorted(app.items()):
            rel = Path(key)
            dest = "{app}" if len(rel.parts) == 1 else "{app}\\" + str(rel.parent)
            directives.append(f'Source: {inno(str(path))}; DestDir: "{dest}"; DestName: {inno(rel.name)}; Flags: ignoreversion')
        (work / "application.iss").write_text("\n".join(directives) + "\n", encoding="utf-8-sig")
        write_icon(work / "subtitles.ico")
        app_bytes = sum(path.stat().st_size for path in app.values())
        stage_bytes = sum(path.stat().st_size for members in groups.values() for path in members.values())
        mib = 1024 * 1024
        subprocess.run([str(iscc.resolve(strict=True)), "/Q", f"/O{delivery}", f"/DAppVersion={version}",
                        f"/DAppBytes={app_bytes}", f"/DInstallMiB={(app_bytes + stage_bytes + mib - 1) // mib}",
                        f"/DStageMiB={(stage_bytes + mib - 1) // mib}",
                        f"/DPackageDir={work}", str(HERE / "offline.iss")], check=True)
        installer = delivery / f"RuZhSubtitles-{version}-Python-Setup-x64.exe"
        with (delivery / "SHA256SUMS-Python.txt").open("x", encoding="ascii", newline="\n") as sums:
            for record in packages.values():
                print(record["sha256"], record["name"], sep="  ", file=sums)
            print(sha256(installer), installer.name, sep="  ", file=sums)
        if old is None:
            (delivery / "dependencies.json").write_text(json.dumps(packages, indent=2) + "\n", encoding="utf8")
        publish_new(delivery, output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ("dist", "assets", "output", "iscc"):
        parser.add_argument("--" + flag, type=Path, required=True)
    parser.add_argument("--reuse-index", type=Path, help="build only Setup, against a previous dependencies.json")
    parser.add_argument("--work-dir", type=Path, help="Keep Inno inputs for local inspection in a fresh directory")
    args = parser.parse_args()
    build(args.dist, args.assets, args.output, args.iscc, args.reuse_index, work_dir=args.work_dir)
