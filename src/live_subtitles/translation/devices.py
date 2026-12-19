"""Device policy and facts reported by the pinned llama.cpp Vulkan backend.

Discovery happens in a short-lived child, never in the GUI or the CPU server.
A candidate is not evidence that any inference ran on it.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
import hashlib
import re
import subprocess
from pathlib import Path

VULKAN_SHA256 = "4df64a5f260cf98879faacd521078a29e834537048e01784d6a91fbfc101a741"
HIDDEN = getattr(subprocess, "CREATE_NO_WINDOW", 0)
MIN_FREE_MIB = 3072
DEVICE_ENV = "RU_ZH_TRANSLATION_DEVICE"
MODES = ("auto", "shared", "cpu")


class Reason(Enum):
    FORCED_CPU = "cpu"
    NO_PLUGIN = "no_plugin"
    INVALID_PLUGIN = "invalid_plugin"
    PROBE_FAILED = "probe_failed"
    NO_DEVICE = "no_device"
    SHARED_ONLY = "shared_only"
    LOW_MEMORY = "low_memory"
    START_FAILED = "start_failed"
    UNCONFIRMED = "unconfirmed"
    DISCONNECTED = "disconnected"


@dataclass(frozen=True)
class Adapter:
    device: str
    name: str
    free_mib: int
    shared: bool | None


@dataclass(frozen=True)
class TranslationRuntime:
    """Immutable worker snapshot. An empty device means recovery is in progress."""

    device: str
    name: str = ""
    layers: int = 0
    total_layers: int = 0
    reason: Reason | None = None

    @property
    def accelerated(self) -> bool:
        return self.device.startswith("Vulkan") and 0 < self.layers <= self.total_layers


def device_override(value: str | None) -> str:
    mode = (value or "").strip().lower()
    if re.fullmatch(r"vulkan[0-9]{1,3}", mode):
        return "Vulkan" + mode[6:]
    return mode if mode in MODES else ""


_DEVICE = re.compile(r"^\s*(Vulkan[0-9]+):\s+(.+?) \(([0-9]+) MiB, ([0-9]+) MiB free\)\s*$")
_MEMORY = re.compile(r"ggml_vulkan:\s+([0-9]+) = (.+?) \| uma: ([01])\b")


def parse_adapters(stdout: bytes, stderr: bytes) -> list[Adapter]:
    # The public list reports free memory, including shared system RAM. The
    # verbose backend lines distinguish UMA from dedicated device memory.
    info = {f"Vulkan{i}": (description, flag == "1")
            for i, description, flag in _MEMORY.findall(stderr.decode("utf8", "replace"))}
    adapters = []
    for line in stdout.decode("utf8", "replace").splitlines():
        match = _DEVICE.fullmatch(line)
        if not match:
            continue
        device, name, total, free = match.groups()
        description, shared = info.get(device, ("", None))
        if not (description == name or description.startswith(name + " (")):
            shared = None
        adapters.append(Adapter(device, name, min(int(free), int(total)), shared))
    return adapters


def select_adapter(adapters: list[Adapter], mode: str) -> Adapter | Reason:
    if mode == "cpu":
        return Reason.FORCED_CPU
    if mode.startswith("Vulkan"):
        eligible = [a for a in adapters if a.device == mode]
    else:
        eligible = [a for a in adapters if a.shared is (mode == "shared")]
    if not eligible:
        if mode == "auto" and any(a.shared for a in adapters):
            return Reason.SHARED_ONLY
        return Reason.NO_DEVICE
    best = max(eligible, key=lambda a: a.free_mib)
    return best if best.free_mib >= MIN_FREE_MIB else Reason.LOW_MEMORY


def backend_path(executable: Path) -> Path:
    return executable.parent.parent.parent / "accelerators/ggml-vulkan.dll"


def backend_environment(executable: Path, env: dict[str, str], *, vulkan: bool) -> dict[str, str]:
    """Keep user Vulkan driver settings, isolate llama.cpp options from unrelated tools."""
    private = {"GGML_BACKEND_PATH", "LLAMA_API_KEY", "HF_TOKEN", "HUGGING_FACE_HUB_TOKEN"}
    child = {key: value for key, value in env.items()
             if key.upper() not in private and not key.upper().startswith("LLAMA_ARG_")}
    if vulkan:
        child["GGML_BACKEND_PATH"] = str(backend_path(executable))
    return child


def probe(executable: Path, env: dict[str, str], mode: str) -> Adapter | Reason:
    if mode == "cpu":
        return Reason.FORCED_CPU
    backend = backend_path(executable)
    if not backend.is_file():
        return Reason.NO_PLUGIN
    try:
        with backend.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != VULKAN_SHA256:
                return Reason.INVALID_PLUGIN
        result = subprocess.run(
            [str(executable), "--verbose", "--list-devices"],
            env=backend_environment(executable, env, vulkan=True), timeout=8,
            capture_output=True, creationflags=HIDDEN, check=True,
        )
        return select_adapter(parse_adapters(result.stdout, result.stderr), mode)
    except (OSError, ValueError, subprocess.SubprocessError):
        return Reason.PROBE_FAILED
