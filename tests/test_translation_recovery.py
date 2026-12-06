from http.client import IncompleteRead
from pathlib import Path
from unittest.mock import Mock

import pytest

from live_subtitles.pipeline.unified import UnifiedPipeline
from live_subtitles.realtime.confirmed_speech import ConfirmedSpeech
from live_subtitles.realtime.segment_processor import SegmentProcessor
from live_subtitles.translation.hy_mt import HyTranslator


def completion(text, reason="stop"):
    return {"choices": [{"message": {"content": text}, "finish_reason": reason}]}


def test_classroom_server_does_not_cache_previous_cues_in_host_memory(monkeypatch):
    asset = Path(__file__)
    model = HyTranslator(asset, asset)
    launch = Mock(side_effect=OSError("test process launch"))
    monkeypatch.setattr("live_subtitles.translation.hy_mt.subprocess.Popen", launch)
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
    monkeypatch.setattr(translator, "_request", request)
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
    monkeypatch.setattr(translator, "_request", request)
    assert translator.translate(source) == text
    assert request.call_count == 1


@pytest.mark.parametrize("bad_responses", [
    [{"choices": []}],
    [{"choices": [{"message": {"content": None}, "finish_reason": "stop"}]}],
    [completion("哈" * 40), completion("哈" * 40)],
    [completion("不完整", "length")],
])
def test_bad_completion_only_fails_that_cue(translator, monkeypatch, bad_responses):
    pipeline = UnifiedPipeline()
    pipeline.translator = translator
    request = Mock(side_effect=[*bad_responses, completion("下一句。")])
    monkeypatch.setattr(translator, "_request", request)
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
    translator._url = "http://127.0.0.1:1"
    monkeypatch.setattr(translator._http, "open", Mock(side_effect=IncompleteRead(b"partial")))
    with pytest.raises(ConnectionError):
        translator.translate("Дальше.")


def test_timeout_discards_stalled_server_before_processing_another_cue(translator, monkeypatch):
    translator._url = "http://127.0.0.1:1"
    close = Mock()
    monkeypatch.setattr(translator, "close", close)
    monkeypatch.setattr(translator._http, "open", Mock(side_effect=TimeoutError("stalled server")))
    with pytest.raises(TimeoutError):
        translator.translate("Следующая фраза.")
    close.assert_called_once_with()
