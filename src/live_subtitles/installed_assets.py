"""Inspect the one local asset set shared by the overlay, worker and installer."""
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import re

from .runtime_paths import application_executable, is_frozen


REQUIRED_FILES = {
    "asr/streaming.json", "asr/features.npz", "asr/v4_rnnt_640ms_stream_step.onnx",
    "asr/v4_rnnt_640ms_stream_frontend.onnx", "asr/v4_rnnt_640ms_e2e_decoder.onnx",
    "asr/v4_rnnt_640ms_e2e_joint.onnx", "asr/v4_rnnt_640ms_e2e_tokenizer.model",
    "vad/silero_vad.onnx", "mt/Hy-MT3-1.8B-Q8_0.gguf", "llama/llama-server.exe",
    "llama/llama-server-impl.dll", "llama/ggml-cpu-x64.dll", "llama/llama-common.dll",
    "llama/llama.dll", "llama/mtmd.dll", "llama/ggml.dll", "llama/ggml-base.dll",
    "llama/libomp.dll", "terminology.json",
}


def display_path(path: Path) -> str:
    try:
        return str(path.expanduser().resolve())
    except (RuntimeError, OSError):
        return str(path)


def _manifest_files(path: Path) -> list[dict]:
    manifest = json.loads(path.read_text(encoding="utf8"))
    version = manifest.get("format") if isinstance(manifest, dict) else None
    if type(version) is not int or version != 1:
        raise ValueError("Unsupported asset manifest")
    entries = manifest.get("files")
    if not isinstance(entries, list) or not entries:
        raise ValueError("Missing asset list")
    seen: set[str] = set()
    for entry in entries:
        if not isinstance(entry, dict):
            raise ValueError("Invalid asset entry")
        name, size, checksum = entry.get("path"), entry.get("bytes"), entry.get("sha256")
        if (not isinstance(name, str) or not name or name.casefold() in seen
                or "\\" in name or ":" in name or any(part in ("", ".", "..") for part in name.split("/"))
                or type(size) is not int or size <= 0
                or not isinstance(checksum, str) or not re.fullmatch(r"[0-9a-f]{64}", checksum)):
            raise ValueError("Invalid or duplicate asset entry")
        seen.add(name.casefold())
    return entries


def asset_directory() -> Path:
    if is_frozen():
        return application_executable().parent / "assets"
    output = Path(__file__).resolve().parents[2] / "output"
    # Keep a pre-upgrade development stage intact for paired replays.
    classroom = output / "classroom" / "assets"
    return classroom if classroom.is_dir() else output / "unified-assets"


@dataclass(frozen=True)
class AssetProblem:
    model_id: str


@dataclass(frozen=True)
class InstalledAssetsReport:
    model_root: Path
    missing_models: tuple[AssetProblem, ...]
    verified: bool = False

    @property
    def ready(self):
        return not self.missing_models


class InstalledAssets:
    def __init__(self, directory=None):
        self.directory = (directory or asset_directory()).resolve()
        self._report = None

    def refresh(self, *, verify=False):
        errors: list[AssetProblem] = []
        try:
            entries = _manifest_files(self.directory / "manifest.json")
            missing = REQUIRED_FILES.difference(entry["path"] for entry in entries)
            errors.extend(AssetProblem(name) for name in sorted(missing))
            for entry in entries:
                path = (self.directory / entry["path"]).resolve()
                if not path.is_relative_to(self.directory):
                    raise ValueError("Asset entry outside installation")
                try:
                    valid = path.stat().st_size == entry["bytes"] and path.is_file()
                    if valid and verify:
                        with path.open("rb") as stream:
                            valid = hashlib.file_digest(stream, "sha256").hexdigest() == entry["sha256"]
                except OSError:
                    valid = False
                if not valid:
                    errors.append(AssetProblem(entry["path"]))
        except (OSError, ValueError, RuntimeError):
            errors.append(AssetProblem("manifest.json"))
        self._report = InstalledAssetsReport(self.directory, tuple(errors), verified=verify and not errors)
        return self._report

    def snapshot(self):
        return self._report or self.refresh()
