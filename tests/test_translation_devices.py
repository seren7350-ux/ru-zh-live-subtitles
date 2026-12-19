"""Launch policy and actual GPU placement without requiring specific hardware."""
from __future__ import annotations

import io
import json
from pathlib import Path
import subprocess
from unittest.mock import Mock
import urllib.error

import pytest

from live_subtitles.gui.runtime_view import runtime_detail, runtime_label
from live_subtitles.preferences import Preferences, validated
from live_subtitles.translation import devices
from live_subtitles.translation.devices import (
    Adapter, DEVICE_ENV, Reason, TranslationRuntime, device_override, parse_adapters, select_adapter,
)
from live_subtitles.translation.hy_mt import HyTranslator
from live_subtitles.translation.llama_server import LlamaServer, OffloadUnconfirmed, Placement


DISCRETE = Adapter("Vulkan2", "AMD Radeon RX 7800 XT", 12288, False)
INTEGRATED = Adapter("Vulkan0", "Intel(R) Iris(R) Xe Graphics", 7346, True)
OFFLOAD = b"0.2 I load_tensors: offloaded 33/33 layers to GPU\r\n"
BUFFER = b"0.3 I load_tensors:     Vulkan2 model buffer size =  1815.26 MiB\r\n"


def test_multi_vendor_adapters_sorted_by_usable_memory_not_vendor_or_index():
    devices = parse_adapters(
        b"Available devices:\r\n"
        b"  Vulkan0: Intel(R) Iris(R) Xe Graphics (8002 MiB, 7346 MiB free)\r\n"
        b"  Vulkan1: NVIDIA GeForce (8192 MiB, 5200 MiB free)\r\n"
        b"  Vulkan2: AMD Radeon RX 7800 XT (16384 MiB, 12288 MiB free)\r\n"
        b"  Vulkan3: Intel(R) Arc(TM) A770 (8192 MiB, 6188 MiB free)\r\n",
        b"ggml_vulkan: 0 = Intel(R) Iris(R) Xe Graphics (Intel Corporation) | uma: 1 | fp16: 1\r\n"
        b"ggml_vulkan: 1 = NVIDIA GeForce (NVIDIA) | uma: 0 | fp16: 1\r\n"
        b"ggml_vulkan: 2 = AMD Radeon RX 7800 XT (AMD) | uma: 0 | fp16: 1\r\n"
        b"ggml_vulkan: 3 = Intel(R) Arc(TM) A770 (Intel Corporation) | uma: 0 | fp16: 1\r\n",
    )
    assert devices[0] == INTEGRATED and devices[2] == DISCRETE
    assert select_adapter(devices, "auto") == DISCRETE
    assert select_adapter([devices[0], devices[3]], "auto") == devices[3]
    assert select_adapter(devices, "shared") == INTEGRATED
    assert select_adapter(devices, "Vulkan1") == devices[1]
    assert select_adapter(devices, "Vulkan7") == Reason.NO_DEVICE
    assert select_adapter(devices, "cpu") == Reason.FORCED_CPU


def test_auto_does_not_mistake_shared_ram_or_unknown_driver_for_discrete_memory():
    assert select_adapter([INTEGRATED], "auto") == Reason.SHARED_ONLY
    assert select_adapter([DISCRETE], "shared") == Reason.NO_DEVICE
    assert select_adapter([], "auto") == Reason.NO_DEVICE
    unknown, = parse_adapters(
        b"Vulkan0: New GPU (8002 MiB, 7346 MiB free)\n",
        b"ggml_vulkan: 0 = Different GPU (vendor) | uma: 0 | other\n",
    )
    assert unknown.shared is None
    assert select_adapter([unknown], "auto") == Reason.NO_DEVICE
    assert select_adapter([unknown], "Vulkan0") == unknown
    low = Adapter("Vulkan1", "Example", 3071, False)
    assert select_adapter([low], "auto") == select_adapter([low], "Vulkan1") == Reason.LOW_MEMORY
    enough = Adapter("Vulkan1", "Example", 3072, False)
    assert select_adapter([enough], "auto") == enough


@pytest.mark.parametrize(("raw", "result"), [
    ("CPU ", "cpu"), (" SHARED", "shared"), ("vULKan12", "Vulkan12"), (None, ""),
    (" other", ""), ("Vulkan1,CPU", ""), ("Vulkan-1", ""), ("", ""),
])
def test_environment_override_is_strict(raw, result):
    assert device_override(raw) == result


def test_device_preference_does_not_record_live_hardware(tmp_path):
    settings = Preferences(tmp_path / "test.json")
    settings.save({"translation_mode": "shared", "translation_runtime": "Vulkan0"})
    assert settings.load() == {"translation_mode": "shared"}
    assert validated({"translation_mode": "Vulkan0", "opacity": 10**400}) == {}


def test_probe_times_out_to_cpu_and_never_modifies_environment(tmp_path, monkeypatch):
    plugin = tmp_path / "accelerators/ggml-vulkan.dll"
    plugin.parent.mkdir()
    plugin.write_bytes(b"fixture")
    executable = tmp_path / "assets/llama/server.exe"
    env = {"GGML_BACKEND_PATH": "old"}
    monkeypatch.setattr(devices, "VULKAN_SHA256", devices.hashlib.sha256(b"fixture").hexdigest())
    launch = Mock(side_effect=subprocess.TimeoutExpired("probe", 8))
    monkeypatch.setattr(subprocess, "run", launch)
    assert devices.probe(executable, env, "auto") == Reason.PROBE_FAILED
    assert env["GGML_BACKEND_PATH"] == "old"
    assert launch.call_args.kwargs["timeout"] == 8


@pytest.mark.parametrize("data", [
    b"", OFFLOAD, BUFFER, OFFLOAD + BUFFER.replace(b"Vulkan2", b"Vulkan0"),
    OFFLOAD.replace(b"33/33", b"0/33") + BUFFER, OFFLOAD + BUFFER.replace(b"1815.26", b"0.00"),
    OFFLOAD.replace(b"33/33", b"34/33") + BUFFER, b"server_run_i: model loaded\n" + OFFLOAD + BUFFER,
])
def test_gpu_requires_layer_and_buffer_evidence_from_same_backend(data):
    placement = Placement(DISCRETE)
    placement.read(io.BytesIO(data))
    with pytest.raises(OffloadUnconfirmed):
        placement.confirmed()


@pytest.mark.parametrize("layers", [20, 33])
def test_actual_offload_is_measured_and_pipe_drained(layers):
    placement = Placement(DISCRETE)
    stream = io.BytesIO(BUFFER + OFFLOAD.replace(b"33/33", f"{layers}/33".encode()) + b"x" * 10000)
    placement.read(stream)
    assert stream.closed
    event = placement.confirmed()
    assert event.accelerated and event.name == DISCRETE.name and event.device == DISCRETE.device
    assert event.layers == layers and event.total_layers == 33
    assert not TranslationRuntime("Vulkan2").accelerated
    assert event.name in runtime_label(event, "zh")
    assert f"{layers}/33" in runtime_detail(event, "ru")


@pytest.mark.parametrize("vulkan", [True, False])
def test_shared_machine_does_not_override_offline_server_options(vulkan):
    executable = Path("app/assets/llama/llama-server.exe")
    original = {"LLAMA_ARG_LOG_FILE": "elsewhere.log", "llama_arg_device": "Vulkan5",
                "LLAMA_ARG_MODEL": "unrelated.gguf", "GGML_BACKEND_PATH": "stale.dll",
                "LLAMA_API_KEY": "unrelated", "hf_token": "private", "HUGGING_FACE_HUB_TOKEN": "other",
                "GGML_VK_KEEPALIVE": "0", "SystemRoot": "windows"}
    env = devices.backend_environment(executable, original, vulkan=vulkan)
    expected = {"SystemRoot": "windows", "GGML_VK_KEEPALIVE": "0"}
    if vulkan:
        expected["GGML_BACKEND_PATH"] = str(Path("app/accelerators/ggml-vulkan.dll"))
    assert env == expected and original["GGML_BACKEND_PATH"] == "stale.dll"


def test_cpu_command_never_loads_external_backend(monkeypatch):
    server = LlamaServer(Path("llama"), Path("mt"), 4)
    launch = Mock(side_effect=OSError("fixture"))
    monkeypatch.setattr(subprocess, "Popen", launch)
    with pytest.raises(OSError, match="fixture"):
        server.start({"GGML_BACKEND_PATH": "rogue.dll"}, Reason.DISCONNECTED)
    args = launch.call_args.args[0]
    assert args[args.index("--device") + 1] == "none"
    assert args[args.index("-ngl") + 1] == "0"
    assert "GGML_BACKEND_PATH" not in launch.call_args.kwargs["env"]
    assert "--api-key" not in args and server._key not in args
    assert launch.call_args.kwargs["env"]["LLAMA_API_KEY"] == server._key


def test_rejected_prompt_does_not_disable_gpu_or_restart_server(monkeypatch):
    tr = HyTranslator(Path(__file__), Path(__file__))
    tr.runtime = TranslationRuntime("Vulkan2", DISCRETE.name, 33, 33)
    monkeypatch.setattr(tr, "prepare", lambda: None)
    tr.server._url = "http://127.0.0.1:1"
    error = urllib.error.HTTPError(tr.server._url, 400, "Bad request", {}, io.BytesIO(b"private"))
    monkeypatch.setattr(tr.server._http, "open", Mock(side_effect=error))
    with pytest.raises(RuntimeError, match="HTTP 400"):
        tr.translate("Тест.")
    assert tr.runtime.accelerated and tr._cpu_reason is None


def test_unconfirmed_backend_emits_only_real_cpu_state(monkeypatch):
    results = []
    tr = HyTranslator(Path(__file__), Path(__file__), on_runtime=results.append)
    monkeypatch.delenv(DEVICE_ENV, raising=False)
    monkeypatch.setattr("live_subtitles.translation.hy_mt.probe", Mock(return_value=DISCRETE))
    cpu = TranslationRuntime("cpu", reason=Reason.UNCONFIRMED)
    monkeypatch.setattr(tr.server, "start", Mock(side_effect=[OffloadUnconfirmed(), cpu]))
    tr.prepare()
    assert results == [cpu] and tr.actual_device == "cpu"


def test_backend_pin_matches_packaging_lock():
    lock = Path(__file__).resolve().parents[1] / "packaging/assets-lock.json"
    assert json.loads(lock.read_text(encoding="utf8"))["vulkan_backend_sha256"] == devices.VULKAN_SHA256


@pytest.mark.parametrize("backend", ["cpu", "Vulkan2"])
def test_idle_exit_invalidates_badge_once_and_recovers_on_demand(backend, monkeypatch):
    states = []
    tr = HyTranslator(Path(__file__), Path(__file__), on_runtime=states.append)
    status = (TranslationRuntime(backend) if backend == "cpu" else
              TranslationRuntime(backend, DISCRETE.name, 33, 33))
    monkeypatch.setattr("live_subtitles.translation.hy_mt.probe", Mock(return_value=DISCRETE))
    start = Mock(return_value=status)
    monkeypatch.setattr(tr.server, "start", start)
    tr.prepare()
    tr.poll_runtime()
    tr.poll_runtime()
    assert start.call_count == 1 and states == [status, TranslationRuntime("")]
    tr.prepare()
    assert states == [status, TranslationRuntime(""), status]


def test_all_status_messages_are_localized():
    for reason in Reason:
        status = TranslationRuntime("cpu", reason=reason)
        assert len({runtime_detail(status, lang) for lang in ["en", "zh", "ru"]}) == 3
