"""Inspect the one local asset set shared by the overlay, worker and installer."""
from dataclasses import dataclass
from functools import lru_cache
import hashlib
import json
from pathlib import Path

from .runtime_paths import application_executable, is_frozen


REQUIRED_FILES = {
    "asr/streaming.json", "asr/features.npz", "asr/v4_rnnt_640ms_stream_step.onnx",
    "asr/v4_rnnt_640ms_stream_frontend.onnx", "asr/v4_rnnt_640ms_e2e_decoder.onnx",
    "asr/v4_rnnt_640ms_e2e_joint.onnx", "asr/v4_rnnt_640ms_e2e_tokenizer.model",
    "vad/silero_vad.onnx", "mt/Hy-MT3-1.8B-Q8_0.gguf", "llama/llama-server.exe",
    "llama/llama-server-impl.dll", "llama/ggml-cpu-x64.dll", "terminology.json",
}


def display_path(path: Path) -> str:
    return str(path.expanduser().resolve())


def asset_directory() -> Path:
    if is_frozen():
        return application_executable().parent / "assets"
    return Path(__file__).resolve().parents[2] / "output" / "unified-assets"


@dataclass(frozen=True)
class AssetProblem:
    model_id: str


@dataclass(frozen=True)
class InstalledAssetsReport:
    model_root: Path
    missing_models: tuple[AssetProblem, ...]

    @property
    def ready(self):
        return not self.missing_models


@lru_cache(maxsize=128)
def _digest(path, size, modified):
    with path.open("rb") as stream:
        digest = hashlib.sha256()
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


class InstalledAssets:
    def __init__(self, directory=None):
        self.directory = (directory or asset_directory()).resolve()
        self._report = None

    def refresh(self, *, verify=False):
        errors: list[AssetProblem] = []
        try:
            manifest = json.loads((self.directory / "manifest.json").read_text(encoding="utf8"))
            if manifest["format"] != 1 or not manifest["files"]:
                raise ValueError("Unsupported asset manifest")
            missing = REQUIRED_FILES.difference(entry["path"] for entry in manifest["files"])
            errors.extend(AssetProblem(name) for name in sorted(missing))
            for entry in manifest["files"]:
                path = (self.directory / entry["path"]).resolve()
                if not path.is_relative_to(self.directory):
                    raise ValueError("Asset entry outside installation")
                try:
                    stat = path.stat()
                    valid = stat.st_size == entry["bytes"] and path.is_file()
                    if valid and verify:
                        valid = _digest(path, stat.st_size, stat.st_mtime_ns) == entry["sha256"]
                except OSError:
                    valid = False
                if not valid:
                    errors.append(AssetProblem(entry["path"]))
        except (OSError, ValueError, TypeError, KeyError):
            errors.append(AssetProblem("manifest.json"))
        self._report = InstalledAssetsReport(self.directory, tuple(errors))
        return self._report

    def snapshot(self):
        return self._report or self.refresh()
