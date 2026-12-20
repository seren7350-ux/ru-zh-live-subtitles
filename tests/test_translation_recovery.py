from http.client import IncompleteRead
import hashlib
import io
import json
import subprocess
import threading
from pathlib import Path
from unittest.mock import Mock
from urllib.error import URLError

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


@pytest.fixture
def gpu_translator(translator, monkeypatch):
    translator.runtime = TranslationRuntime("Vulkan0", "Example", 33, 33)
    child = Mock()
    child.poll.return_value = None
    monkeypatch.setattr(translator.server, "child", child)
    return translator


@pytest.mark.parametrize("bad", ["里" * 249, "哈" * 40, "名字" + "," * 126, ",你自己" * 40, "你好。\n" * 40])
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
    monkeypatch.setattr(translator.server, "stop", close)
    monkeypatch.setattr(translator.server._http, "open", Mock(side_effect=TimeoutError("stalled server")))
    with pytest.raises(TimeoutError):
        translator.translate("Следующая фраза.")
    close.assert_called_once_with()


@pytest.mark.parametrize("complete", [True, False])
def test_pretranslation_requires_one_complete_response(gpu_translator, monkeypatch, complete):
    translator = gpu_translator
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


def test_repetitive_pretranslation_never_occupies_a_retry(gpu_translator, monkeypatch):
    translator = gpu_translator
    request = Mock(return_value=completion("里" * 249, "length"))
    monkeypatch.setattr(translator.server, "request", request)
    with pytest.raises(RuntimeError, match="repetitive"):
        translator.translate("Тест.", speculative=True)
    assert request.call_count == 1


@pytest.mark.parametrize("error", [TimeoutError("gpu"), URLError(TimeoutError("gpu"))])
def test_speculation_timeout_keeps_live_gpu_for_confirmed_cue(gpu_translator, monkeypatch, error):
    translator = gpu_translator
    logger = Mock()
    monkeypatch.setattr("live_subtitles.translation.hy_mt.diagnostic_logger", lambda: logger)
    request = Mock(side_effect=[error, completion("确定。")])
    monkeypatch.setattr(translator.server, "request", request)
    with pytest.raises(type(error)):
        translator.translate("Да.", speculative=True)
    assert request.call_count == 1 and translator._cpu_reason is None
    assert translator.server.running and translator.actual_device == "Vulkan0"
    logger.warning.assert_called_once()
    assert "Да." not in str(logger.warning.call_args)
    assert translator.translate("Да.") == "确定。"
    assert [call.kwargs["timeout"] for call in request.call_args_list] == [5, 60]


def test_speculation_disconnect_still_invalidates_gpu(gpu_translator, monkeypatch):
    request = Mock(side_effect=URLError(ConnectionResetError()))
    monkeypatch.setattr(gpu_translator.server, "request", request)
    with pytest.raises(URLError):
        gpu_translator.translate("Да.", speculative=True)
    assert request.call_count == 1 and gpu_translator._cpu_reason == Reason.DISCONNECTED
    assert not gpu_translator.server.running


@pytest.mark.parametrize("backend", ["cpu", "Vulkan0"])
def test_speculation_never_cold_starts_or_targets_cpu(translator, monkeypatch, backend):
    translator.runtime = TranslationRuntime(backend, "Example", 33, 33)
    if backend == "cpu":
        child = Mock()
        child.poll.return_value = None
        monkeypatch.setattr(translator.server, "child", child)
    monkeypatch.setattr(translator, "prepare", lambda: pytest.fail("No cold start for speculation"))
    monkeypatch.setattr(translator.server, "request", lambda *_a, **_kw: pytest.fail("Unexpected request"))
    with pytest.raises(RuntimeError, match="active GPU"):
        translator.translate("Тест.", speculative=True)
    assert translator.actual_device == "cpu"
    if backend == "cpu":
        assert translator.server.running
    else:
        assert not translator.runtime.device


@pytest.mark.parametrize("body", [b'{"choices":', b'{"text":"\xff"}'])
def test_invalid_response_only_recovers_when_backend_exited(gpu_translator, monkeypatch, body):
    server = gpu_translator.server
    server._url = "http://127.0.0.1:1"
    monkeypatch.setattr(server._http, "open", Mock(side_effect=[io.BytesIO(body), io.BytesIO(body)]))
    with pytest.raises(ValueError, match="invalid JSON"):
        server.request("/test")
    server.child.poll.return_value = 11
    with pytest.raises(ConnectionError, match="exited"):
        server.request("/test")


@pytest.mark.parametrize("failure", [True, False])
def test_close_interrupts_pending_translation_without_restart_or_publication(monkeypatch, failure):
    states = []
    model = HyTranslator(Path(__file__), Path(__file__), on_runtime=states.append)
    model.runtime = TranslationRuntime("Vulkan0", "Example", 33, 33)
    child = Mock()
    child.poll.return_value = None
    model.server.child = child
    started, release = threading.Event(), threading.Event()
    errors = []

    def request(*args, **kwargs):
        started.set()
        assert release.wait(2.)
        if failure:
            raise ConnectionResetError()
        return completion("不再发布")

    def run():
        try:
            model.translate("Тест.")
        except RuntimeError as exc:
            errors.append(str(exc))

    monkeypatch.setattr(model.server, "request", request)
    monkeypatch.setattr(model.server, "start", Mock(side_effect=AssertionError("unexpected restart")))
    thread = threading.Thread(target=run)
    thread.start()
    assert started.wait(1)
    try:
        model.close()
        model.close()
    finally:
        release.set()
        thread.join(1)
    assert not thread.is_alive() and len(errors) == 1 and "closed" in errors[0]
    child.terminate.assert_called_once()
    assert not states and model.runtime is None
    with pytest.raises(RuntimeError, match="closed"):
        model.prepare()


def test_child_kill_timeout_is_bounded_and_does_not_log_command(translator, caplog):
    server = translator.server
    child = Mock()
    child.poll.return_value = None
    child.wait.side_effect = subprocess.TimeoutExpired(["private-command"], 1.)
    server.child = child
    server.close()
    child.kill.assert_called_once()
    assert child.wait.call_count == 2
    assert all(0 < call.kwargs["timeout"] < 5 for call in child.wait.call_args_list)
    assert "private-command" not in caplog.text
    with pytest.raises(RuntimeError, match="closed"):
        server.start({}, Reason.FORCED_CPU)


@pytest.mark.parametrize("exitcode", [None, 73])
def test_failed_job_assignment_preserves_process_health_and_cleanup(translator, monkeypatch, exitcode):
    child = Mock(_handle=123, stderr=None)
    child.poll.return_value = exitcode
    server = translator.server
    monkeypatch.setattr("live_subtitles.windows_job.ChildProcessJob", Mock(side_effect=PermissionError("job denied")))
    monkeypatch.setattr(subprocess, "Popen", Mock(return_value=child))
    monkeypatch.setattr(server, "request", Mock(return_value={"status": "ok"}))
    if exitcode is None:
        status = server.start({}, Reason.FORCED_CPU)
        assert status.device == "cpu" and server.running
        server.close()
        child.terminate.assert_called_once()
        child.wait.assert_called_once()
    else:
        with pytest.raises(RuntimeError, match="exitcode=73"):
            server.start({}, Reason.FORCED_CPU)
        child.terminate.assert_not_called()
        server.request.assert_not_called()
    assert server.child is None


def test_close_during_gpu_health_check_cannot_launch_a_fallback(monkeypatch):
    callback = Mock()
    model = HyTranslator(Path(__file__), Path(__file__), on_runtime=callback)
    child = Mock(_handle=123, stderr=io.BytesIO())
    child.poll.return_value = None
    launch = Mock(return_value=child)
    monkeypatch.setattr(subprocess, "Popen", launch)
    monkeypatch.setattr("live_subtitles.windows_job.ChildProcessJob", Mock(side_effect=PermissionError()))
    monkeypatch.setattr("live_subtitles.translation.hy_mt.probe",
                        Mock(return_value=Adapter("Vulkan0", "GPU", 4096, False)))
    started, release = threading.Event(), threading.Event()

    def health(*args, **kwargs):
        started.set()
        assert release.wait(4)
        return {"status": "ok"}

    monkeypatch.setattr(model.server, "request", health)
    errors = []

    def prepare():
        try:
            model.prepare()
        except RuntimeError as exc:
            errors.append(str(exc))

    worker = threading.Thread(target=prepare)
    worker.start()
    try:
        assert started.wait(2)
        model.close()
    finally:
        release.set()
        worker.join(2)
    assert not worker.is_alive() and len(errors) == 1 and "closed" in errors[0]
    assert launch.call_count == 1 and model.server.child is None
    callback.assert_not_called()


def test_blocked_device_notification_does_not_hold_the_child_open():
    entered, release, closed = threading.Event(), threading.Event(), threading.Event()

    def notify(_):
        entered.set()
        assert release.wait(5)

    model = HyTranslator(Path(__file__), Path(__file__), on_runtime=notify)
    child = Mock(stderr=None)
    child.poll.return_value = None
    model.server.child = child
    thread = threading.Thread(target=model._publish, args=(TranslationRuntime("cpu"),))
    thread.start()
    assert entered.wait(2)

    def close():
        model.close()
        closed.set()

    closer = threading.Thread(target=close)
    closer.start()
    try:
        assert closed.wait(2)
        child.terminate.assert_called_once()
        assert model.runtime is None
    finally:
        release.set()
        thread.join(2)
        closer.join(2)


@pytest.mark.parametrize("item", ["\0", "key\n", "bad\rline", "\ud800", " " * 4, "x" * 161])
def test_glossary_rejects_invalid_keys_and_values(item, tmp_path):
    glossary = tmp_path / "terms.json"
    for record in ({item: "译"}, {"ключ": item}):
        glossary.write_text(json.dumps(record), encoding="utf8")
        with pytest.raises(ValueError, match="terminology"):
            HyTranslator(Path(__file__), Path(__file__), glossary=glossary)


def test_glossary_normalizes_keys_and_rejects_deep_nesting(tmp_path):
    glossary = tmp_path / "terms.json"
    glossary.write_text(json.dumps({" Ключ ": " 关键词 "}), encoding="utf-8-sig")
    model = HyTranslator(Path(__file__), Path(__file__), glossary=glossary)
    assert model.terminology.custom == {"ключ": "关键词"}
    glossary.write_text("[" * 10000 + "]" * 10000, encoding="utf8")
    with pytest.raises(ValueError, match="nesting"):
        HyTranslator(Path(__file__), Path(__file__), glossary=glossary)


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
