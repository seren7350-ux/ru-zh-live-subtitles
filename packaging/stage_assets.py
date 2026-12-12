"""Stage only the locked runtime files, verifying the supplied upstream downloads."""
import argparse
import hashlib
import json
import shutil
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LLAMA_BINARIES = {"llama-server.exe", "llama-server-impl.dll", "llama-common.dll", "llama.dll", "mtmd.dll",
                  "ggml.dll", "ggml-base.dll", "libomp.dll", "LICENSE-LLVM-OpenMP"}


def is_llama_runtime_file(name: str) -> bool:
    return name in LLAMA_BINARIES or (name.startswith("ggml-cpu-") and name.endswith(".dll"))


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def stage_vulkan(archive_path: Path, target: Path) -> None:
    lock = json.loads(Path(__file__).with_name("assets-lock.json").read_text())
    if digest(archive_path) != lock["vulkan_archive_sha256"]:
        raise ValueError("Unrecognized llama.cpp Vulkan archive.")
    # Keep it outside the auto-discovery directory so CPU fallback never loads Vulkan.
    with zipfile.ZipFile(archive_path) as archive:
        member, = (m for m in archive.infolist() if Path(m.filename).name == "ggml-vulkan.dll")
        target.mkdir(parents=True, exist_ok=True)
        with archive.open(member) as source, (target / "ggml-vulkan.dll").open("xb") as out:
            shutil.copyfileobj(source, out)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("asr", "mt", "vad", "llama_zip", "llama_license", "target"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--vulkan-zip", type=Path)
    args = parser.parse_args()
    lock = json.loads(Path(__file__).with_name("assets-lock.json").read_text())
    if digest(args.llama_zip) != lock["llama_archive_sha256"]:
        parser.error("Unrecognized llama.cpp binary archive.")
    if args.target.exists():
        parser.error("Select an unused asset directory.")
    origins = {"asr": args.asr / "rnnt-streaming-640ms" / "fp32", "mt": args.mt, "vad": args.vad}
    files = {}
    for key, (size, sha) in lock["files"].items():
        group, name = key.split("/")
        source = (ROOT / "src/live_subtitles/vendor/gigaam-v4-features.npz" if name == "features.npz"
                  else origins[group] / name)
        if source.stat().st_size != size or digest(source) != sha:
            raise ValueError(f"Asset fingerprint mismatch: {key}")
        files[key] = source
    files.update({"terminology.json": ROOT / "benchmarks/mathematics_glossary.json",
                  "licenses/GigaAM-model.txt": args.asr / "LICENSE",
                  "licenses/GigaAM-export-Apache.txt": args.asr / "LICENSE-APACHE-2.0",
                  "licenses/GigaAM-NOTICE.txt": args.asr / "NOTICE",
                  "licenses/Hy-MT3.txt": args.mt / "LICENSE.txt", "licenses/Silero.txt": args.vad / "LICENSE",
                  "licenses/llama.cpp.txt": args.llama_license})
    for key, source in files.items():
        dest = args.target / key
        dest.parent.mkdir(exist_ok=True, parents=True)
        shutil.copyfile(source, dest)
    with zipfile.ZipFile(args.llama_zip) as archive:
        present = set()
        for member in archive.infolist():
            name = Path(member.filename).name
            if is_llama_runtime_file(name):
                dest = args.target / "llama" / name
                dest.parent.mkdir(exist_ok=True)
                with archive.open(member) as source, dest.open("xb") as target:
                    shutil.copyfileobj(source, target)
                present.add(name)
        if not LLAMA_BINARIES <= present or "ggml-cpu-x64.dll" not in present:
            raise ValueError("Incomplete llama.cpp CPU runtime.")
    entries = [dict(path=p.relative_to(args.target).as_posix(), bytes=p.stat().st_size, sha256=digest(p))
               for p in sorted(args.target.rglob("*")) if p.is_file()]
    (args.target/"manifest.json").write_text(json.dumps(dict(format=1, files=entries), indent=2)+"\n", "utf8")
    if args.vulkan_zip:
        stage_vulkan(args.vulkan_zip, args.target.parent / "accelerators")


if __name__ == "__main__":
    main()
