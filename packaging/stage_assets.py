"""Stage only the locked runtime files, verifying the supplied upstream downloads."""
import argparse
import hashlib
import json
import shutil
import time
import zipfile
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
TERMINOLOGY = ROOT / "resources/terminology.json"
LLAMA_BINARIES = {"llama-server.exe", "llama-server-impl.dll", "llama-common.dll", "llama.dll", "mtmd.dll",
                  "ggml.dll", "ggml-base.dll", "libomp.dll", "LICENSE-LLVM-OpenMP"}


def is_llama_runtime_file(name: str) -> bool:
    return name in LLAMA_BINARIES or (name.startswith("ggml-cpu-") and name.endswith(".dll"))


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def publish_new(source: Path, destination: Path) -> None:
    """Publish on the same volume. Newly written DLLs can be briefly locked on Windows."""
    delays = iter((.03, .08, .2, .5))
    while True:
        if destination.exists():
            raise FileExistsError(destination)
        try:
            source.rename(destination)
            return
        except PermissionError as exc:
            delay = next(delays, None)
            if (delay is None or getattr(exc, "winerror", None) not in (5, 32, 33)
                    or not source.exists()):
                raise
            time.sleep(delay)


def _asset_lock() -> dict:
    return json.loads(Path(__file__).with_name("assets-lock.json").read_text(encoding="utf-8"))


def _unpack_vulkan(archive_path: Path, destination: Path, lock: dict) -> None:
    if digest(archive_path) != lock["vulkan_archive_sha256"]:
        raise ValueError("Unrecognized llama.cpp Vulkan archive.")
    with zipfile.ZipFile(archive_path) as archive:
        member, = (m for m in archive.infolist() if Path(m.filename).name == "ggml-vulkan.dll")
        with archive.open(member) as source, destination.open("xb") as out:
            shutil.copyfileobj(source, out)
    if digest(destination) != lock["vulkan_backend_sha256"]:
        raise ValueError("Unrecognized llama.cpp Vulkan backend.")


def stage_vulkan(archive_path: Path, target: Path) -> None:
    # Keep it outside the auto-discovery directory so CPU fallback never loads Vulkan.
    dest = target / "ggml-vulkan.dll"
    if dest.exists():
        raise FileExistsError(dest)
    target.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=target.parent, prefix=".stage-vulkan-") as temp:
        staged = Path(temp) / dest.name
        _unpack_vulkan(archive_path, staged, _asset_lock())
        target.mkdir(exist_ok=True)
        publish_new(staged, dest)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("asr", "mt", "vad", "llama_zip", "llama_license", "target"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--vulkan-zip", type=Path)
    args = parser.parse_args()
    if args.target.exists():
        parser.error("Select an unused asset directory.")
    lock = _asset_lock()
    if digest(args.llama_zip) != lock["llama_archive_sha256"]:
        parser.error("Unrecognized llama.cpp binary archive.")
    plugin = args.target.parent / "accelerators" / "ggml-vulkan.dll"
    if args.vulkan_zip and (plugin.exists() or args.target == plugin.parent):
        parser.error("Select an unused Vulkan backend location.")
    args.target.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=args.target.parent, prefix=".stage-assets-") as temp:
        staged = Path(temp) / "assets"
        staged.mkdir()
        backend = Path(temp) / plugin.name
        if args.vulkan_zip:
            _unpack_vulkan(args.vulkan_zip, backend, lock)
        _stage_assets(args, lock, staged)
        if args.vulkan_zip:
            plugin.parent.mkdir(exist_ok=True)
            publish_new(backend, plugin)
        try:
            publish_new(staged, args.target)
        except BaseException:
            if args.vulkan_zip:
                publish_new(plugin, backend)
            raise


def _stage_assets(args, lock: dict, target: Path) -> None:
    origins = {"asr": args.asr / "rnnt-streaming-640ms" / "fp32", "mt": args.mt, "vad": args.vad}
    files = {}
    for key, (size, _) in lock["files"].items():
        group, name = key.split("/")
        source = (ROOT / "src/live_subtitles/vendor/gigaam-v4-features.npz" if name == "features.npz"
                  else origins[group] / name)
        if source.stat().st_size != size:
            raise ValueError(f"Asset fingerprint mismatch: {key}")
        files[key] = source
    files.update({"terminology.json": TERMINOLOGY,
                  "licenses/GigaAM-model.txt": args.asr / "LICENSE",
                  "licenses/GigaAM-export-Apache.txt": args.asr / "LICENSE-APACHE-2.0",
                  "licenses/GigaAM-NOTICE.txt": args.asr / "NOTICE",
                  "licenses/Hy-MT3.txt": args.mt / "LICENSE.txt", "licenses/Silero.txt": args.vad / "LICENSE",
                  "licenses/llama.cpp.txt": args.llama_license})
    for source in files.values():
        if not source.is_file():
            raise FileNotFoundError(source)
    with zipfile.ZipFile(args.llama_zip) as archive:
        present = set()
        for member in archive.infolist():
            name = Path(member.filename).name
            if is_llama_runtime_file(name):
                dest = target / "llama" / name
                dest.parent.mkdir(exist_ok=True)
                with archive.open(member) as source, dest.open("xb") as out:
                    shutil.copyfileobj(source, out)
                present.add(name)
        if not LLAMA_BINARIES <= present or "ggml-cpu-x64.dll" not in present:
            raise ValueError("Incomplete llama.cpp CPU runtime.")
    for key, source in files.items():
        dest = target / key
        dest.parent.mkdir(exist_ok=True, parents=True)
        shutil.copyfile(source, dest)
    _write_manifest(target, lock)


def _write_manifest(target: Path, lock: dict) -> None:
    entries = []
    for path in sorted(target.rglob("*")):
        if not path.is_file():
            continue
        key = path.relative_to(target).as_posix()
        size, checksum = path.stat().st_size, digest(path)
        if key in lock["files"] and [size, checksum] != lock["files"][key]:
            raise ValueError(f"Asset fingerprint mismatch: {key}")
        entries.append(dict(path=key, bytes=size, sha256=checksum))
    (target / "manifest.json").write_text(
        json.dumps(dict(format=1, files=entries), indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
