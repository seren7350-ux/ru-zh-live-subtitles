"""Make an independent offline stage from a verified older development stage."""
import argparse
from pathlib import Path
import shutil
from tempfile import mkdtemp

from stage_assets import TERMINOLOGY, _asset_lock, _write_manifest, digest, publish_new
from live_subtitles.installed_assets import InstalledAssets, _manifest_files
from live_subtitles.translation.terminology import Terminology, read


def restage(source: Path, destination: Path) -> Path:
    source = source.resolve(strict=True)
    destination = destination.resolve()
    if destination.exists() or destination.is_relative_to(source):
        raise ValueError("Choose a new directory outside the existing assets.")
    if not InstalledAssets(source).refresh(verify=True).ready:
        raise ValueError("Existing assets failed manifest verification.")
    entries = _manifest_files(source / "manifest.json")
    if {e["path"] for e in entries} | {"manifest.json"} != {
            p.relative_to(source).as_posix() for p in source.rglob("*") if p.is_file()}:
        raise ValueError("Unexpected files in the existing stage.")
    lock = _asset_lock()
    for entry in entries:
        expected = lock["files"].get(entry["path"])
        if expected and expected != [entry["bytes"], entry["sha256"]]:
            raise ValueError("Stored model does not match the pinned model.")
    backend = source.parent / "accelerators" / "ggml-vulkan.dll"
    if backend.exists() and digest(backend) != lock["vulkan_backend_sha256"]:
        raise ValueError("Unrecognized Vulkan backend.")
    Terminology(read(TERMINOLOGY))
    destination.parent.mkdir(parents=True, exist_ok=True)
    staged = Path(mkdtemp(prefix=".restage-", dir=destination.parent))
    try:
        _copy_stage(source, staged, entries, backend, lock)
        publish_new(staged, destination)
    except Exception as exc:
        # Do not select a partially populated directory on the next launch.
        exc.add_note(f"Unpublished staging files: {staged}")
        raise
    return destination / "assets"


def _copy_stage(source: Path, staged: Path, entries: list[dict], backend: Path, lock: dict) -> None:
    # Never hard-link the glossary, manifest or weights back to the baseline.
    target = staged / "assets"
    for entry in entries:
        key = entry["path"]
        output = target / key
        output.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(TERMINOLOGY if key == "terminology.json" else source / key, output)
        if key != "terminology.json" and digest(output) != entry["sha256"]:
            raise ValueError(f"Copy verification failed for {key}.")
    if backend.exists():
        plugin = staged / "accelerators" / backend.name
        plugin.parent.mkdir()
        shutil.copyfile(backend, plugin)
        if digest(plugin) != lock["vulkan_backend_sha256"]:
            raise ValueError("Vulkan copy failed verification.")
    _write_manifest(target, lock)
    if not InstalledAssets(target).refresh(verify=True).ready:
        raise ValueError("Restaged asset verification failed.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    print(restage(args.source, args.destination))
