"""Fetch locked inputs and stage the original v1.5.2 model data for a Mac bundle."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path, PurePosixPath
import shutil
import subprocess
from zipfile import ZipFile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
PACKS = ("gigaam-v4-fp32", "silero-vad", "hy-mt3-q8_0")
RELEASE = "https://github.com/seren7350-ux/ru-zh-live-subtitles/releases/download/v0.6.0/"


def digest(path: Path) -> str:
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def load(name: str) -> dict:
    return json.loads((HERE.parent / name).read_bytes())


def download(url: str, expected: str, directory: Path) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / url.rsplit("/", 1)[-1]
    if not target.exists():
        print(f"Fetching {target.name}", flush=True)
        subprocess.run([
            "curl", "--fail", "--location", "--silent", "--show-error",
            "--proto", "=https", "--proto-redir", "=https", "--retry", "4",
            "--connect-timeout", "25", "--max-time", "900",
            "--output", str(target), url,
        ], check=True)
    if not target.is_file() or digest(target) != expected:
        raise ValueError(f"Incorrect SHA-256 for {target.name}")
    return target


def fetch_runtime(directory: Path) -> dict[str, Path]:
    urls = load("macos/runtime.json")
    return {key: download(record["url"], record["sha256"], directory)
            for key, record in urls.items()}


def fetch_models(directory: Path) -> dict[str, Path]:
    deps = load("native-deps.json")
    return {name: download(RELEASE + deps[name]["name"], deps[name]["sha256"], directory)
            for name in PACKS}


def unpack_models(inputs: dict[str, Path], assets: Path, pins: dict) -> None:
    for name in PACKS:
        with ZipFile(inputs[name]) as archive:
            for member in archive.infolist():
                relative = PurePosixPath(member.filename).relative_to("assets")
                parts = relative.parts
                allowed = (relative.as_posix() in pins or
                           (len(parts) == 2 and parts[0] == "licenses" and relative.suffix == ".txt"))
                if not allowed or ".." in parts or "\\" in member.filename:
                    raise ValueError(f"Unexpected file in {name}: {member.filename}")
                destination = assets / relative
                destination.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(member) as source, destination.open("xb") as output:
                    shutil.copyfileobj(source, output, length=1024 * 1024)


def model_groups(pins: dict) -> dict[str, list[str]]:
    groups = {
        "gigaam-v4-fp32": ["licenses/GigaAM-model.txt", "licenses/GigaAM-export-Apache.txt",
                          "licenses/GigaAM-NOTICE.txt"],
        "silero-vad": ["licenses/Silero.txt"],
        "hy-mt3-q8_0": ["licenses/Hy-MT3.txt"],
    }
    packs = {"asr": "gigaam-v4-fp32", "vad": "silero-vad", "mt": "hy-mt3-q8_0"}
    for key in pins:
        path = PurePosixPath(key)
        if path.suffix in {".onnx", ".model", ".gguf"}:
            groups[packs[path.parts[0]]].append(key)
    return groups


def reuse_models(app: Path, assets: Path, groups: dict[str, list[str]]) -> None:
    # Only static data named by this checkout. Ignore the input app's
    # executable, libraries, links, preferences and its manifest.
    source = app.resolve(strict=True) / "Contents/Resources/assets"
    for names in groups.values():
        for key in names:
            path = source / key
            if path.resolve(strict=True) != path or not path.is_file():
                raise ValueError(f"Expected a regular model or license file: {key}")
            dest = assets / key
            dest.parent.mkdir(parents=True, exist_ok=True)
            with path.open("rb") as src, dest.open("xb") as dst:
                shutil.copyfileobj(src, dst, length=1024 * 1024)


def verify_groups(entries: list[dict], groups: dict[str, list[str]]) -> None:
    # Validate the same sorted member list as build_offline.file_manifest,
    # including license texts, without rereading gigabytes of data.
    deps = load("native-deps.json")
    digests = {item["path"]: item["sha256"] for item in entries}
    for pack, keys in groups.items():
        rows = "".join(f"{digests[key]}|assets/{key}\n" for key in sorted(keys))
        if hashlib.sha256(rows.encode("utf8")).hexdigest() != deps[pack]["files_sha256"]:
            raise ValueError(f"Unexpected model or license data in {pack}")


def stage_models(inputs: dict[str, Path], assets: Path, reuse: Path | None = None) -> None:
    pins = load("assets-lock.json")["files"]
    groups = model_groups(pins)
    assets.mkdir(parents=True)
    if reuse is not None:
        reuse_models(reuse, assets, groups)
    else:
        unpack_models(inputs, assets, pins)
    shutil.copyfile(ROOT / "native/macos/streaming.json", assets / "asr/streaming.json")
    shutil.copyfile(ROOT / "src/live_subtitles/vendor/gigaam-v4-features.npz", assets / "asr/features.npz")
    shutil.copyfile(ROOT / "resources/terminology.json", assets / "terminology.json")
    entries = []
    for item in sorted(p for p in assets.rglob("*") if p.is_file()):
        key = item.relative_to(assets).as_posix()
        size, sha = item.stat().st_size, digest(item)
        if key in pins and [size, sha] != pins[key]:
            raise ValueError(f"Model mismatch: {key}")
        entries.append({"path": key, "bytes": size, "sha256": sha})
    missing = set(pins).difference(e["path"] for e in entries)
    if missing:
        raise ValueError(f"Missing model data: {missing}")
    verify_groups(entries, groups)
    (assets / "manifest.json").write_text(json.dumps({"format": 1, "files": entries}, indent=2) + "\n",
                                           encoding="utf8")
