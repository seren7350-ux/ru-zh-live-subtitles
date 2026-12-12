from http.client import IncompleteRead
import hashlib
import io
import json
from pathlib import Path
from unittest.mock import Mock

import pytest

from live_subtitles.pipeline.unified import UnifiedPipeline
from live_subtitles.realtime.confirmed_speech import ConfirmedSpeech
from live_subtitles.realtime.segment_processor import SegmentProcessor
from live_subtitles.translation.hy_mt import HyTranslator
from live_subtitles.translation import devices
from live_subtitles.translation.devices import Adapter, Reason, TranslationRuntime


def completion(text, reason="stop"):
    return {"choices": [{"message": {"content": text}, "finish_reason": reason}]}


def test_classroom_server_does_not_cache_previous_cues_in_host_memory(monkeypatch):
    asset = Path(__file__)
    model = HyTranslator(asset, asset)
    launch = Mock(side_effect=OSError("test process launch"))
    monkeypatch.setattr("live_subtitles.translation.llama_server.subprocess.Popen", launch)
    with pytest.raises(OSError, match="test process launch"):
        model.prepare()
    command = launch.call_args.args[0]
    assert command[command.index("--cache-ram") + 1] == "0"


@pytest.fixture
def translator(monkeypatch):
    fixture = Path(__file__)
    model = HyTranslator(fixture, fixture)
    monkeypatch.setattr(model, "prepare", lambda: None)
    return model


@pytest.mark.parametrize("bad", ["里" * 249, "哈" * 40, "名字" + "," * 126, ",你自己" * 40])
def test_classroom_loop_retried_once_with_same_context(translator, monkeypatch, bad):
    request = Mock(side_effect=[completion(bad, "length"), completion("这是一个名字。")])
    monkeypatch.setattr(translator.server, "request", request)
    assert translator.translate("Это имя.") == "这是一个名字。"
    before, after = [call.args[1] for call in request.call_args_list]
    assert before["messages"] == after["messages"]
    assert after["repeat_penalty"] > before["repeat_penalty"]


@pytest.mark.parametrize(("source", "text"), [
    ("Да, да, да.", "对，对，对。"),
    ("Это число.", "1000000000000000000000"),
    ("Прочитайте «哈哈哈哈哈哈哈哈哈哈哈哈».", "哈哈哈哈哈哈哈哈哈哈哈哈"),
])
def test_ordinary_or_quoted_repetitions_are_preserved(translator, monkeypatch, source, text):
    request = Mock(return_value=completion(text))
    monkeypatch.setattr(translator.server, "request", request)
    assert translator.translate(source) == text
    assert request.call_count == 1


@pytest.mark.parametrize("bad_responses", [
    [{"choices": []}],
    [{"choices": [{"message": {"content": None}, "finish_reason": "stop"}]}],
    [completion("哈" * 40), completion("哈" * 40)],
    [completion("不完整", "length")],
    [completion("半\0句")],
    [completion("半\ud802句")],
])
def test_bad_completion_only_fails_that_cue(translator, monkeypatch, bad_responses):
    pipeline = UnifiedPipeline()
    pipeline.translator = translator
    request = Mock(side_effect=[*bad_responses, completion("下一句。")])
    monkeypatch.setattr(translator.server, "request", request)
    worker = SegmentProcessor(pipeline)
    worker.start()
    for i in (1, 2):
        speech = ConfirmedSpeech(0, 16000, 0., 1., False, "Следующее предложение.", .01)
        worker.enqueue(i, speech)
    worker.finish()
    first, second = worker.results
    assert not first.succeeded and first.error_stage == "translation"
    assert second.succeeded and second.chinese_text == "下一句。"
    assert worker.fatal_error is None and not worker.fatal_event.is_set()
    assert request.call_count == len(bad_responses) + 1


def test_truncated_http_response_becomes_a_recoverable_connection_error(translator, monkeypatch):
    translator.server._url = "http://127.0.0.1:1"
    monkeypatch.setattr(translator.server._http, "open", Mock(side_effect=IncompleteRead(b"partial")))
    with pytest.raises(ConnectionError):
        translator.translate("Дальше.")


def test_timeout_discards_stalled_server_before_processing_another_cue(translator, monkeypatch):
    translator.server._url = "http://127.0.0.1:1"
    close = Mock()
    monkeypatch.setattr(translator.server, "close", close)
    monkeypatch.setattr(translator.server._http, "open", Mock(side_effect=TimeoutError("stalled server")))
    with pytest.raises(TimeoutError):
        translator.translate("Следующая фраза.")
    close.assert_called_once_with()


@pytest.mark.parametrize("complete", [True, False])
def test_pretranslation_requires_one_complete_response(translator, monkeypatch, complete):
    translator.server._url = "http://127.0.0.1:1"
    body = completion("这是一个测试的完整翻译。", "stop" if complete else None)
    request = Mock(return_value=io.BytesIO(json.dumps(body).encode()))
    monkeypatch.setattr(translator.server._http, "open", request)
    if complete:
        assert translator.translate("Тест.", speculative=True) == "这是一个测试的完整翻译。"
    else:
        with pytest.raises(RuntimeError, match="finish"):
            translator.translate("Тест.", speculative=True)
    assert request.call_count == 1 and request.call_args.kwargs["timeout"] == 5
    assert "stream" not in json.loads(request.call_args.args[0].data)


def test_repetitive_pretranslation_never_occupies_a_retry(translator, monkeypatch):
    request = Mock(return_value=completion("里" * 249, "length"))
    monkeypatch.setattr(translator.server, "request", request)
    with pytest.raises(RuntimeError, match="repetitive"):
        translator.translate("Тест.", speculative=True)
    assert request.call_count == 1


def test_stalled_pretranslation_leaves_cpu_recovery_to_the_confirmed_cue(translator, monkeypatch):
    translator.runtime = TranslationRuntime("Vulkan0", "Example", 33, 33)
    request = Mock(side_effect=[TimeoutError("gpu"), completion("确定。")])
    monkeypatch.setattr(translator.server, "request", request)
    with pytest.raises(TimeoutError):
        translator.translate("Да.", speculative=True)
    assert request.call_count == 1 and translator._cpu_reason == Reason.DISCONNECTED
    assert translator.translate("Да.") == "确定。"


def test_gpu_startup_failure_removes_plugin_before_cpu_retry(monkeypatch):
    model = HyTranslator(Path(__file__), Path(__file__))
    gpu = Adapter("Vulkan0", "GPU", 5000, False)
    start = Mock(side_effect=[RuntimeError("startup failed"), TranslationRuntime("cpu"), TranslationRuntime("cpu")])
    probe = Mock(return_value=gpu)
    monkeypatch.setattr("live_subtitles.translation.hy_mt.probe", probe)
    monkeypatch.setattr(model.server, "start", start)
    model.prepare()
    model.prepare()
    assert [call.args[1] for call in start.call_args_list] == [gpu, Reason.START_FAILED, Reason.START_FAILED]
    probe.assert_called_once()


def test_gpu_probe_requires_verified_plugin_and_available_discrete_memory(tmp_path, monkeypatch):
    executable = tmp_path / "assets/llama/llama-server.exe"
    plugin = tmp_path / "accelerators/ggml-vulkan.dll"
    plugin.parent.mkdir()
    plugin.write_bytes(b"test only")
    probe = Mock(return_value=Mock(stdout=(
        b"  Vulkan0: Intel Iris (8002 MiB, 7346 MiB free)\n"
        b"  Vulkan1: NVIDIA GPU (4000 MiB, 900 MiB free)\n"
        b"  Vulkan2: NVIDIA GPU (8000 MiB, 6000 MiB free)\n"), stderr=(
        b"ggml_vulkan: 0 = Intel Iris (Intel) | uma: 1 |\n"
        b"ggml_vulkan: 1 = NVIDIA GPU (NVIDIA) | uma: 0 |\n"
        b"ggml_vulkan: 2 = NVIDIA GPU (NVIDIA) | uma: 0 |\n")))
    monkeypatch.setattr(devices.subprocess, "run", probe)
    assert devices.probe(executable, {}, "auto") == Reason.INVALID_PLUGIN
    monkeypatch.setattr(devices, "VULKAN_SHA256", hashlib.sha256(plugin.read_bytes()).hexdigest())
    assert devices.probe(executable, {}, "cpu") == Reason.FORCED_CPU
    probe.assert_not_called()
    env = {}
    assert devices.probe(executable, env, "auto") == Adapter("Vulkan2", "NVIDIA GPU", 6000, False)
    assert probe.call_args.kwargs["env"]["GGML_BACKEND_PATH"] == str(plugin)
    assert "GGML_BACKEND_PATH" not in env


def test_cpu_disconnect_restarts_once_for_the_same_confirmed_source(translator, monkeypatch):
    from urllib.error import URLError

    translator.runtime = TranslationRuntime("cpu", reason=Reason.FORCED_CPU)
    request = Mock(side_effect=[ConnectionResetError(), completion("恢复。"),
                                URLError(ConnectionRefusedError()), ConnectionResetError()])
    monkeypatch.setattr(translator.server, "request", request)
    assert translator.translate("Восстановление.") == "恢复。"
    assert request.call_args_list[0] == request.call_args_list[1]
    with pytest.raises(ConnectionError):
        translator.translate("Дальше.")
    assert request.call_count == 4
    assert translator._cpu_reason is None


def test_translation_retries_confirmed_cue_on_cpu_after_gpu_disconnect(translator, monkeypatch):
    translator.runtime = TranslationRuntime("Vulkan0", "Example", 33, 33)
    request = Mock(side_effect=[ConnectionResetError(), completion("测试。")])
    monkeypatch.setattr(translator.server, "request", request)

    def prepare():
        if translator._cpu_reason == Reason.DISCONNECTED:
            translator.runtime = TranslationRuntime("cpu", reason=Reason.DISCONNECTED)

    monkeypatch.setattr(translator, "prepare", prepare)
    assert translator.translate("Тест.") == "测试。"
    assert translator.last_metrics.device == "cpu"
    assert request.call_count == 2
