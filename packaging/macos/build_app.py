"""Build a standalone Apple Silicon application. No Homebrew or Python at runtime."""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import platform
import plistlib
import re
import shutil
import struct
import subprocess
import sys
import tarfile
import tomllib
from zipfile import ZipFile

from prepare import HERE, ROOT, fetch_models, fetch_runtime, stage_models
from signing import assess

BUNDLE = "RuZhSubtitles.app"
EXECUTABLE = "ru-zh-subtitles"
VERSION = tomllib.loads((ROOT / "Cargo.toml").read_text(encoding="utf8"))["package"]["version"]
MIN_OS = os.environ.get("MACOSX_DEPLOYMENT_TARGET", "14.0")


def run(*args) -> str:
    return subprocess.check_output([str(s) for s in args], text=True).strip()


def build_icon(destination: Path, work: Path) -> None:
    """The project's ICO stores individual PNGs. Preserve native small sizes."""
    data = (ROOT / "native/subtitles.ico").read_bytes()
    iconset = work / "Subtitles.iconset"
    iconset.mkdir()
    for index in range(struct.unpack_from("<H", data, 4)[0]):
        width, _, _, _, _, _, length, offset = struct.unpack_from("<4B2H2I", data, 6 + index * 16)
        size = width or 256
        if size in {16, 32, 64, 128, 256}:
            png = data[offset:offset + length]
            if not png.startswith(b"\x89PNG\r\n\x1a\n"):
                raise ValueError("Unexpected icon encoding")
            if size != 64:
                (iconset / f"icon_{size}x{size}.png").write_bytes(png)
            if size in {32, 64, 256}:
                edge = size // 2
                (iconset / f"icon_{edge}x{edge}@2x.png").write_bytes(png)
    for size, name in [(512, "icon_256x256@2x"), (512, "icon_512x512"), (1024, "icon_512x512@2x")]:
        run("sips", "-z", size, size, iconset / "icon_256x256.png", "--out", iconset / (name + ".png"))
    run("iconutil", "-c", "icns", iconset, "-o", destination)


def native_files(inputs: dict[str, Path], folder: Path, licenses: Path, work: Path) -> None:
    """Copy only the ARM64 inference libraries and their local server."""
    with ZipFile(inputs["portaudio"]) as z:
        base = "_sounddevice_data/portaudio-binaries/"
        universal = work / "portaudio-universal.dylib"
        universal.write_bytes(z.read(base + "libportaudio.dylib"))
        (licenses / "PortAudio.md").write_bytes(z.read(base + "README.md"))
        (licenses / "sounddevice.txt").write_bytes(z.read("sounddevice-0.5.5.dist-info/licenses/LICENSE"))
        run("lipo", universal, "-thin", "arm64", "-output", folder / "libportaudio.dylib")
    with tarfile.open(inputs["onnxruntime"]) as archive:
        for item in archive.getmembers():
            path = Path(item.name)
            if not item.isfile():
                continue
            if path.name in {"LICENSE", "ThirdPartyNotices.txt"}:
                target = licenses / ("onnxruntime-" + path.name)
            elif path.name == "libonnxruntime.dylib" and path.parent.name == "lib":
                target = folder / "libonnxruntime.dylib"
            else:
                continue
            with archive.extractfile(item) as src, target.open("xb") as dst:
                shutil.copyfileobj(src, dst)
    if not (folder / "libonnxruntime.dylib").is_file() or not (licenses / "onnxruntime-LICENSE").is_file():
        raise RuntimeError("Incomplete ONNX Runtime archive")
    links = []
    with tarfile.open(inputs["llama"]) as archive:
        for item in archive.getmembers():
            name = Path(item.name).name
            if name == "LICENSE" and item.isfile():
                (licenses / "llama.cpp.txt").write_bytes(archive.extractfile(item).read())
                continue
            if not (name == "llama-server" or (name.endswith(".dylib") and name.startswith(
                    ("libggml", "libllama.", "libllama-common.", "libmtmd.", "libllama-server-impl.")))):
                continue
            dest = folder / name
            if item.issym():
                if Path(item.linkname).name != item.linkname or not name.endswith(".dylib"):
                    raise ValueError("Unexpected symlink")
                links.append((dest, item.linkname))
            elif item.isfile():
                with archive.extractfile(item) as src, dest.open("xb") as dst:
                    shutil.copyfileobj(src, dst)
    for dest, relative in links:
        dest.symlink_to(relative)
    for dest, _ in links:
        if not dest.resolve(strict=True).is_relative_to(folder):
            raise ValueError("A library links outside the application")
    for name in ["libllama-server-impl.dylib", "libggml-metal.dylib", "llama-server", "libggml-cpu.dylib"]:
        if not (folder / name).is_file():
            raise ValueError(f"Missing native runtime: {name}")
    if not (licenses / "llama.cpp.txt").is_file():
        raise ValueError("Missing llama.cpp license")


def link_and_sign(path: Path) -> None:
    """Resolve all non-system dependencies from this one Frameworks directory."""
    path.chmod(0o755)
    run("lipo", path, "-verify_arch", "arm64")
    info = run("otool", "-l", path)
    minimum = re.search(r"^\s*minos\s+(\d+\.\d+)", info, re.M)
    if minimum and tuple(map(int, minimum[1].split("."))) > tuple(map(int, MIN_OS.split("."))):
        raise RuntimeError(f"{path.name} needs macOS {minimum[1]} or newer")
    # The locked llama.cpp binaries use @rpath with a sibling-relative search
    # directory. Validate it rather than rewriting the Mach-O load commands.
    use_siblings = "path @loader_path (offset" in info
    own_ids = run("otool", "-D", path).splitlines()[1:] if path.suffix == ".dylib" else []
    for row in run("otool", "-L", path).splitlines()[1:]:
        dependency = row.strip().split(" (compatibility")[0]
        if dependency in own_ids or dependency.startswith(("/usr/lib/", "/System/Library/")):
            continue
        leaf = Path(dependency).name
        if not (path.parent / leaf).is_file():
            raise ValueError(f"{path.name} needs an unbundled library: {dependency}")
        if dependency != "@loader_path/" + leaf and not (use_siblings and dependency == "@rpath/" + leaf):
            raise ValueError(f"Unexpected load path for {path.name}: {dependency}")
    run("codesign", "--force", "--sign", "-", "--timestamp=none", path)


def metadata(contents: Path, resources: Path) -> None:
    names = {
        "en": ("Live Subtitles", "Listen to Russian speech for offline Chinese subtitles. Audio stays on this Mac."),
        "zh-Hans": ("俄中实时字幕", "使用麦克风将俄语语音离线翻译成中文字幕，音频只在本机处理。"),
        "ru": ("Субтитры", "Для перевода русской речи на китайский нужен микрофон. Звук обрабатывается на этом Mac."),
    }
    info = {
        "CFBundleIdentifier": "io.github.seren7350-ux.ru-zh-live-subtitles",
        "CFBundleExecutable": EXECUTABLE, "CFBundleName": "RuZhSubtitles",
        "CFBundleDisplayName": names["en"][0], "CFBundlePackageType": "APPL",
        "CFBundleVersion": VERSION, "CFBundleShortVersionString": VERSION,
        "CFBundleDevelopmentRegion": "en", "CFBundleInfoDictionaryVersion": "6.0",
        "LSMinimumSystemVersion": MIN_OS, "CFBundleIconFile": "Subtitles.icns",
        "NSHighResolutionCapable": True, "NSPrincipalClass": "NSApplication",
        "NSMicrophoneUsageDescription": names["en"][1],
    }
    (contents / "Info.plist").write_bytes(plistlib.dumps(info))
    for lang, (title, message) in names.items():
        path = resources / (lang + ".lproj")
        path.mkdir()
        (path / "InfoPlist.strings").write_text(
            f'"CFBundleDisplayName" = "{title}";\n"NSMicrophoneUsageDescription" = "{message}";\n',
            encoding="utf-8")


def build(exe: Path, stage: Path, cache: Path, work: Path, models_from: Path | None = None) -> Path:
    if sys.platform != "darwin" or platform.machine() != "arm64":
        raise RuntimeError("Build on an Apple Silicon Mac")
    if run(exe, "--version") != VERSION:
        raise ValueError("Version mismatch")
    inputs = fetch_runtime(cache)
    work.mkdir(parents=True)
    app = stage / BUNDLE
    contents = app / "Contents"
    resources = contents / "Resources"
    libs = contents / "Frameworks"
    licenses = resources / "licenses"
    for folder in [contents / "MacOS", libs, licenses]:
        folder.mkdir(parents=True)
    main = contents / "MacOS" / EXECUTABLE
    shutil.copy2(exe, main)
    run("lipo", main, "-verify_arch", "arm64")
    metadata(contents, resources)
    build_icon(resources / "Subtitles.icns", work)
    native_files(inputs, libs, licenses, work)
    for file in sorted(libs.iterdir()):
        if not file.is_symlink():
            link_and_sign(file)
    print("Testing bundled llama.cpp", flush=True)
    print(run(libs / "llama-server", "--list-devices"))
    sys.path.insert(0, str(HERE.parent))
    from build_native import rust_licenses
    rust_licenses(licenses / "rust-licenses.txt", "aarch64-apple-darwin")
    for file in [ROOT / "THIRD_PARTY_NOTICES.md", *(HERE.parent / "notices").glob("*.txt"),
                 *(ROOT / "src/live_subtitles/vendor").glob("*-LICENSE.txt")]:
        shutil.copyfile(file, licenses / file.name)
    shutil.copyfile(HERE / "help.txt", resources / "model-assets-setup.txt")
    stage_models({} if models_from is not None else fetch_models(cache), resources / "assets", models_from)
    entitlements = work / "audio.plist"
    entitlements.write_bytes(plistlib.dumps({"com.apple.security.device.audio-input": True}))
    run("codesign", "--force", "--sign", "-", "--timestamp=none", "--entitlements", entitlements, app)
    assess(app)
    print(f"Local application: {app}")
    return app


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for opt in ("exe", "stage", "cache", "work"):
        parser.add_argument("--" + opt, required=True, type=lambda s: Path(s).resolve())
    parser.add_argument("--models-from", type=Path, help="Copy verified static models from a previous .app")
    build(**vars(parser.parse_args()))
