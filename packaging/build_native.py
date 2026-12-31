"""Assemble the Rust desktop installer against the published v0.6.0 packs.

The original runtime archive is used at build time solely for the three
native libraries, their notices and MSVC redist. No Python is installed.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import tomllib
from zipfile import ZipFile

from build_offline import COMPONENTS, component, file_manifest, inno
from stage_assets import ROOT, TERMINOLOGY, digest

HERE = Path(__file__).resolve().parent
NATIVE = ROOT / "native"
RUNTIME = {
    "runtime/onnxruntime/capi/onnxruntime.dll": "runtime/onnxruntime.dll",
    "runtime/onnxruntime/capi/onnxruntime_providers_shared.dll": "runtime/onnxruntime_providers_shared.dll",
    "runtime/_sounddevice_data/portaudio-binaries/libportaudio64bit.dll": "runtime/libportaudio64bit.dll",
    "runtime/licenses/PortAudio/README.md": "runtime/licenses/PortAudio/README.md",
    "runtime/licenses/onnxruntime/onnxruntime/LICENSE": "runtime/licenses/onnxruntime/LICENSE",
    "runtime/licenses/onnxruntime/onnxruntime/ThirdPartyNotices.txt": "runtime/licenses/onnxruntime/ThirdPartyNotices.txt",
    **{"runtime/" + f: f for f in ("MSVCP140_1.dll", "msvcp140.dll", "vcruntime140_1.dll", "vcruntime140.dll")},
}


def rust_licenses(target: Path, platform: str = "x86_64-pc-windows-msvc") -> None:
    meta = json.loads(subprocess.check_output(
        ["cargo", "metadata", "--format-version", "1", "--filter-platform", platform,
         "--offline", "--locked"], cwd=ROOT))
    with target.open("w", encoding="utf8") as stream:
        for pkg in sorted(meta["packages"], key=lambda v: v["id"]):
            if not pkg["source"]:
                continue
            base = Path(pkg["manifest_path"]).parent
            files = [p for p in base.iterdir() if p.is_file() and
                     p.name.lower().startswith(("licen", "copying", "notice"))]
            if not files:
                raise ValueError(f"Missing license for {pkg['name']}")
            print(f"{pkg['name']} {pkg['version']}   {pkg['license']}", file=stream)
            for file in sorted(files):
                print(f"\n{file.name}\n{file.read_text('utf8')}", file=stream)
            print("\n" + "-" * 72 + "\n", file=stream)


def write_checksums(installer: Path, deps: dict) -> None:
    with installer.with_name("SHA256SUMS.txt").open("x", encoding="ascii", newline="\n") as f:
        for key in COMPONENTS:
            if key != "python-cpu":
                print(deps[key]["sha256"], deps[key]["name"], sep="  ", file=f)
        print(digest(installer), installer.name, sep="  ", file=f)


def build(exe: Path, assets: Path, packages: Path, work: Path, output: Path, iscc: Path) -> Path:
    version = tomllib.loads((ROOT / "Cargo.toml").read_text("utf8"))["package"]["version"]
    numeric, _, suffix = version.partition("-")
    revision = suffix.removeprefix("dev.") if suffix.startswith("dev.") else "0"
    if not revision.isdigit() or not 0 <= int(revision) <= 65535:
        raise ValueError("Invalid native installer revision")
    lock = json.loads((HERE / "assets-lock.json").read_text("utf8"))
    deps = json.loads((HERE / "native-deps.json").read_text("utf8"))
    records = json.loads((assets / "manifest.json").read_text("utf8"))
    entries = {item["path"]: item for item in records["files"]}
    if records["format"] != 1 or len(entries) != len(records["files"]):
        raise ValueError("Invalid model manifest")
    if any((entries[key]["bytes"], entries[key]["sha256"]) != tuple(pin)
           for key, pin in lock["files"].items()):
        raise ValueError("Unexpected model version")
    if digest(TERMINOLOGY) != entries["terminology.json"]["sha256"]:
        raise ValueError("The staged terminology differs from the checkout")
    root = assets.parent
    plugin = root / "accelerators/ggml-vulkan.dll"
    if digest(plugin) != lock["vulkan_backend_sha256"]:
        raise ValueError("Unexpected Vulkan backend")
    output.mkdir(exist_ok=True, parents=True)
    installer = output / f"RuZhSubtitles-{version}-Setup-x64.exe"
    for target in (installer, output / "SHA256SUMS.txt"):
        if target.exists():
            raise FileExistsError(target)
    work.mkdir(parents=True)
    app = {
        "ru-zh-subtitles.exe": exe,
        "assets/manifest.json": assets / "manifest.json",
        "accelerators/ggml-vulkan.dll": plugin,
        "model-assets-setup.txt": work / "model-assets-setup.txt",
        "runtime/licenses/THIRD_PARTY_NOTICES.md": ROOT / "THIRD_PARTY_NOTICES.md",
    }
    guide = (ROOT / "docs/model-assets-setup.md").read_text("utf8").split("<!-- stable-143 -->")[0]
    (work / "model-assets-setup.txt").write_text(guide.strip() + "\n", encoding="utf-8-sig")
    groups = {k: {} for k in COMPONENTS if k != "python-cpu"}
    for key, entry in entries.items():
        path = (assets / key).resolve(strict=True)
        if not path.is_relative_to(assets) or path.stat().st_size != entry["bytes"] or digest(path) != entry["sha256"]:
            raise ValueError(f"Invalid offline asset {key}")
        relative = "assets/" + key
        group = component(relative, lock["files"])
        if group is None:
            if key not in ("asr/features.npz", "asr/streaming.json", "terminology.json"):
                raise ValueError(f"Unpinned asset {key}")
            app[relative] = path
        else:
            groups[group][relative] = path
    for path in (HERE / "notices").glob("llama-*-LICENSE.txt"):
        groups["llama-cpu"]["runtime/licenses/llama.cpp/" + path.name] = path
    for path in (ROOT / "src/live_subtitles/vendor").glob("*-LICENSE.txt"):
        app["runtime/licenses/" + path.name] = path
    runtime = deps["python-cpu"]
    archive = packages / runtime["name"]
    if digest(archive) != runtime["sha256"]:
        raise ValueError("Wrong native runtime input")
    with ZipFile(archive) as z:
        for name, destination in RUNTIME.items():
            path = work / destination
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(z.read(name))
            app[destination] = path
    rust_licenses(work / "rust-licenses.txt")
    app["runtime/licenses/rust-licenses.txt"] = work / "rust-licenses.txt"
    metadata, directives = [], []
    stage_bytes = 0
    for i, (group, members) in enumerate(groups.items()):
        listing = file_manifest(members)
        record = deps[group]
        if hashlib.sha256(listing.encode()).hexdigest() != record["files_sha256"]:
            raise ValueError(f"Unexpected content for {group}")
        size = sum(p.stat().st_size for p in members.values())
        stage_bytes += size
        metadata.append(f"@{record['name']}|{record['sha256']}|{size}\n{listing}")
        directives.append(f'Source: "{{tmp}}\\component-{i}\\*"; DestDir: "{{app}}"; Flags: external '
                          f'ignoreversion recursesubdirs createallsubdirs; Check: NeedsPackage({i})')
    for key, path in sorted(app.items()):
        relative = Path(key)
        dest = "{app}" if len(relative.parts) == 1 else "{app}\\" + str(relative.parent)
        directives.append(f'Source: {inno(str(path))}; DestDir: "{dest}"; '
                          f'DestName: {inno(relative.name)}; Flags: ignoreversion')
    (work / "application.iss").write_text("\n".join(directives) + "\n", encoding="utf-8-sig")
    (work / "dependencies.txt").write_text("".join(metadata), encoding="utf-8-sig")
    shutil.copyfile(NATIVE / "subtitles.ico", work / "subtitles.ico")
    app_bytes = sum(p.stat().st_size for p in app.values())
    mib = 1024 * 1024
    subprocess.run([str(iscc), "/Q", f"/O{output}", f"/DAppVersion={version}",
                    f"/DNativeVersion={numeric}.{revision}", f"/DAppBytes={app_bytes}",
                    f"/DInstallMiB={(app_bytes + stage_bytes + mib - 1) // mib}",
                    f"/DStageMiB={(stage_bytes + mib - 1) // mib}",
                    f"/DPackageDir={work}", str(HERE / "offline.iss")], check=True)
    write_checksums(installer, deps)
    print(installer, digest(installer))
    return installer


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ("exe", "assets", "packages", "work", "output", "iscc"):
        parser.add_argument("--" + flag, type=lambda v: Path(v).resolve(), required=True)
    build(**vars(parser.parse_args()))
