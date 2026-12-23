"""Exercise the real local HTTP adapter with synthetic SSE frames, without a model."""
import io
import json
from pathlib import Path
from unittest.mock import Mock

import pytest

from live_subtitles.translation.devices import Adapter, Reason, TranslationRuntime
from live_subtitles.translation.hy_mt import HyTranslator
from live_subtitles.translation import llama_server
from live_subtitles.translation.streaming import Continuation, chat_completion, first_clause


PREFIX = "服务器已返回结果，"
FINAL = PREFIX + "客户端随后保存文件。"
SOURCE = "Сервер вернул результат, и клиент сохранил файл."


@pytest.mark.parametrize("available, expected", [(1, 1), (2, 2), (4, 4), (8, 4), (16, 8), (20, 8), (64, 8)])
def test_translation_threads_follow_affinity_and_preserve_overrides(available, expected, monkeypatch):
    monkeypatch.setattr(llama_server, "_available_cpus", lambda: available)
    files = Path(__file__), Path(__file__)
    assert HyTranslator(*files).server.threads == expected
    assert HyTranslator(*files, threads=3).server.threads == 3


@pytest.mark.parametrize(("enabled", "target", "budget"), [
    (True, Reason.FORCED_CPU, "24"),
    (True, Reason.DISCONNECTED, "24"),
    (False, Reason.FORCED_CPU, "0"),
    (True, Adapter("Vulkan0", "Example", 4096, False), "0"),
])
def test_only_cpu_prefill_sessions_use_a_bounded_history_cache(monkeypatch, enabled, target, budget):
    asset = Path(__file__)
    server = HyTranslator(asset, asset, cpu_prompt_cache=enabled).server
    launch = Mock(side_effect=OSError("no process"))
    monkeypatch.setattr(llama_server.subprocess, "Popen", launch)
    with pytest.raises(OSError, match="no process"):
        server.start({"LLAMA_ARG_CACHE_RAM": "8192"}, target)
    args = launch.call_args.args[0]
    assert "LLAMA_ARG_CACHE_RAM" not in launch.call_args.kwargs["env"]
    assert args.count("--cache-ram") == 1 and args[args.index("--cache-ram") + 1] == budget
    assert ("--kv-unified" in args) == (budget == "24")
    assert args[args.index("--parallel") + 1] == "1"
    assert "--offline" in args and "--slot-save-path" not in args


def data(row):
    return b"data: " + json.dumps(row, ensure_ascii=False).encode() + b"\n\n"


def event(text, reason=None):
    return data({"choices": [{"index": 0, "delta": {"content": text}, "finish_reason": reason}]})


def complete(text=FINAL, reason="stop"):
    return io.BytesIO(json.dumps({"choices": [{"message": {"content": text},
                                             "finish_reason": reason}]}).encode())


def stream(*chunks, reason="stop"):
    return io.BytesIO(b": keepalive\n\n" + data({"choices": [{"delta": {"role": "assistant"}}]})
                      + b"".join(event(c) for c in chunks)
                      + event("", reason) + data({"usage": {}, "choices": []}) + b"data: [DONE]\n\n")


@pytest.fixture
def engine(monkeypatch):
    translator = HyTranslator(Path(__file__), Path(__file__))
    translator.runtime = TranslationRuntime("cpu")
    translator.prepare = Mock()
    translator.server.child = Mock()
    translator.server.child.poll.return_value = None
    translator.server._url = "http://127.0.0.1:1"
    monkeypatch.setattr(translator.server, "stop", Mock())
    return translator


@pytest.mark.parametrize("source", [
    "如果第一个条件成立，那么比较下一行。", "虽然系统已经启动，还没有输出。",
    "当服务器关闭时，客户端会退出。", "本次连接的端口号是，四千零一。",
    "它是一个很长的术语", "这里有一个结论，我们", "先看，后面一行。", "你好。\n下面开始上课。",
    "第一项、第二项、第三项，再分析结果。", "他说“这个结果对，接着算下去”。",
    "不允许输入空值的，这种限制很有用。", "需要确保数字至少，达到五千。",
    "第一个字段是\0空的，然后再试。", "如果不成立，不能执行删除，则会失败。",
    "现在可以删除文件，前提是已经备份。", "所有数据都已保存，但这句话是错的。",
    "该程序将自动退出，除非重置时间。", "假设这个数为正，我们可以取对数。",
    "这台设备可以接受连接， 而不是立即关闭。",
])
def test_no_open_phrase_or_artificial_fragment(source):
    assert first_clause(source) == ""


def test_confirmed_stream_emits_once_after_the_first_clause_has_a_continuation(engine):
    observed = []
    engine.server._http.open = Mock(return_value=stream(*FINAL))
    translated = engine.translate(SOURCE, on_clause=observed.append)
    assert observed == [PREFIX]
    assert translated == FINAL
    assert engine.last_metrics.output_characters == len(FINAL)
    request = engine.server._http.open.call_args.args[0]
    assert json.loads(request.data)["stream"] is True


def test_bundled_server_initial_null_role_frame_keeps_streaming_enabled(engine):
    opening = data({"choices": [{"finish_reason": None, "index": 0,
                                 "delta": {"role": "assistant", "content": None}}]})
    closing = data({"choices": [{"finish_reason": "stop", "index": 0, "delta": {}}]})
    body = opening + b"\n" + event(PREFIX) + event("客户端") + event("随后保存文件。") + closing + b"data: [DONE]\n"
    request = engine.server._http.open = Mock(side_effect=[io.BytesIO(body), io.BytesIO(body)])
    observed = []
    for _ in range(2):
        assert engine.translate(SOURCE, on_clause=observed.append) == FINAL
    assert observed == [PREFIX, PREFIX] and request.call_count == 2
    assert all(json.loads(call.args[0].data)["stream"] for call in request.call_args_list)


@pytest.mark.parametrize("data", [
    b"noise\n", b"data: {]\n", b"data: null\n", data({"choices": [0]}),
    data({"choices": [{"delta": {}, "index": 1}]}), data({"choices": [{"delta": None}]}),
    event(None), event(123), pytest.param(event("x" * 32769), id="oversize"),
    data({"choices": [{"delta": {"role": "user", "content": None}}]}),
    event("word") + data({"choices": [{"delta": {"role": "assistant", "content": None}}]}),
    event("a", "stop") + event("b", "stop"),
    event("hi") + b"data: [DONE]\n", event("hi", "stop"),
    event("   ", "stop") + b"data: [DONE]\n",
    event("unfinished", "unknown") + b"data: [DONE]\n",
    event("bad\0text", "stop") + b"data: [DONE]\n",
])
def test_incomplete_or_corrupt_frames_are_never_completions(data):
    with pytest.raises((ConnectionError, ValueError)):
        chat_completion(io.BytesIO(data), lambda _: None)


@pytest.mark.parametrize("broken", [
    b"", b"data: [DONE]\n", b"not an event\n", b"data: {bad}\n",
    event("invalid", "unknown") + b"data: [DONE]\n",
])
def test_retry_after_prefix_is_atomic_and_preserves_the_final(engine, broken):
    parts = []
    engine.server._http.open = Mock(side_effect=[
        io.BytesIO(event(PREFIX) + event("客户端") + broken), complete(),
    ])
    assert engine.translate(SOURCE, on_clause=parts.append) == FINAL
    first, retry = [json.loads(c.args[0].data) for c in engine.server._http.open.call_args_list]
    assert first.pop("stream") and retry == first
    assert parts == [PREFIX]


def test_repeated_translation_is_retried_without_new_partial_text(engine):
    outputs = []
    engine.server._http.open = Mock(side_effect=[stream("哈哈" * 20 + "，测试句子。"), complete()])
    assert engine.translate(SOURCE, on_clause=outputs.append) == FINAL
    assert outputs == []
    assert "stream" not in json.loads(engine.server._http.open.call_args.args[0].data)


def test_bad_stream_disables_partial_delivery_for_the_next_cue(engine):
    observed = []
    engine.server._http.open = Mock(side_effect=[io.BytesIO(b"bad frame"), complete(), complete()])
    for _ in range(2):
        assert engine.translate(SOURCE, on_clause=observed.append) == FINAL
    assert not observed
    requests = [json.loads(call.args[0].data) for call in engine.server._http.open.call_args_list]
    assert [bool(p.get("stream")) for p in requests] == [True, False, False]


def test_display_pipe_failure_does_not_restart_the_model_or_lose_the_cue(engine):
    engine.server._http.open = Mock(return_value=stream(*FINAL))
    callback = Mock(side_effect=BrokenPipeError())
    assert engine.translate(SOURCE, on_clause=callback) == FINAL
    engine.server.stop.assert_not_called()
    callback.assert_called_once_with(PREFIX)
    assert engine.server._http.open.call_count == 1


def test_retry_never_splices_the_old_clause_onto_a_new_translation(engine):
    parts = []
    correction = "客户端在服务器返回后保存文件。"
    engine.server._http.open = Mock(side_effect=[io.BytesIO(event(PREFIX + "客户端")), complete(correction)])
    assert engine.translate(SOURCE, on_clause=parts.append) == correction
    assert parts == [PREFIX]


def test_output_budget_exhaustion_is_still_an_error_after_a_clause(engine):
    engine.server._http.open = Mock(return_value=stream(*FINAL, reason="length"))
    parts = []
    with pytest.raises(RuntimeError, match="output limit"):
        engine.translate(SOURCE, on_clause=parts.append)
    assert parts == [PREFIX]


def test_no_prefix_on_full_gpu_or_speculative_request(engine):
    engine.runtime = TranslationRuntime("Vulkan0", "Example", 33, 33)
    engine.server._http.open = Mock(side_effect=[complete(), complete()])
    parts = []
    for speculative in (False, True):
        assert engine.translate(SOURCE, on_clause=parts.append, speculative=speculative) == FINAL
    assert not parts
    assert not engine.prefill(SOURCE, "")
    assert all("stream" not in json.loads(c.args[0].data) for c in engine.server._http.open.call_args_list)


def test_prefill_never_commits_text_or_changes_final_prompt(engine):
    request = engine.server._http.open = Mock(side_effect=[complete("错", "length"), complete()])
    assert engine.prefill(SOURCE, "")
    assert engine.last_metrics is None
    engine.prepare.assert_not_called()
    assert engine.translate(SOURCE) == FINAL
    warm, final = [json.loads(c.args[0].data) for c in request.call_args_list]
    assert warm["max_tokens"] == 1 and warm["cache_prompt"]
    assert final["max_tokens"] == 256 and warm["messages"] == final["messages"]


def test_prefill_failure_disables_only_the_optimization(engine):
    engine.server._http.open = Mock(side_effect=[TimeoutError(), complete()])
    assert not engine.prefill(SOURCE, "")
    assert not engine.prefill(SOURCE, "")
    assert engine.translate(SOURCE) == FINAL
    engine.server.stop.assert_not_called()
    assert engine.server._http.open.call_count == 2


def test_cold_or_unbounded_prefill_never_contacts_server(engine):
    engine.server._http.open = Mock()
    assert not engine.prefill("я" * 2000, "")
    assert not engine.prefill(SOURCE, "a" * 240)
    engine.server.child = None
    assert not engine.prefill(SOURCE, "")
    engine.server._http.open.assert_not_called()


LEFT = Continuation("Сервер успешно обработал запрос,", PREFIX)
RIGHT = "клиент сохранил файл."


@pytest.mark.parametrize("separator", ["，", ", ", " ， "])
def test_clause_separator_cannot_lead_the_next_card(engine, separator):
    prior = Continuation(LEFT.source, "服务器已处理请求")
    suffix = "但仍有13条消息没有发出。"
    engine.server._http.open = Mock(return_value=complete(prior.target + separator + suffix))
    assert engine.translate(RIGHT, continuation=prior) == suffix
    assert prior.target == "服务器已处理请求"


@pytest.mark.parametrize("tail", [",5秒后结束。", "， 5个任务。", "，，请等待。", "，"])
def test_doubtful_numeric_join_or_broken_separator_uses_standalone_translation(engine, tail):
    prior = Continuation(LEFT.source, "剩余时间为20")
    engine.server._http.open = Mock(side_effect=[complete(prior.target + tail), complete("结果已保存。")])
    assert engine.translate(RIGHT, continuation=prior) == "结果已保存。"
    assert engine.server._http.open.call_count == 2


def test_continuation_sends_both_clauses_and_only_archives_new_translation(engine):
    request = engine.server._http.open = Mock(side_effect=[complete("无关", "length"), complete()])
    assert engine.prefill(RIGHT, "", continuation=LEFT)
    observed = []
    assert engine.translate(RIGHT, continuation=LEFT, on_clause=observed.append) == "客户端随后保存文件。"
    assert not observed
    a, b = [json.loads(c.args[0].data) for c in request.call_args_list]
    assert a["messages"] == b["messages"][:1]
    assert a["messages"][0]["content"].endswith(LEFT.source + " " + RIGHT)
    assert b["messages"][-1] == {"role": "assistant", "content": PREFIX}
    assert engine.last_metrics.output_characters == len(FINAL) - len(PREFIX)
    assert engine.last_metrics.input_characters == len(RIGHT)


@pytest.mark.parametrize("answer,finish", [
    ("", "stop"), ("改了第一句，客户端已保存。", "stop"), (PREFIX, "stop"),
    (PREFIX + PREFIX + "文件保存好了。", "stop"), (FINAL, "length"),
    (PREFIX + "哈哈" * 10, "stop"), (PREFIX + "500", "stop"),
])
def test_untrusted_continuation_is_retranslated_independently(engine, answer, finish):
    request = engine.server._http.open = Mock(side_effect=[complete(answer, finish), complete("客户端保存了文件。")])
    assert engine.translate(RIGHT, continuation=LEFT) == "客户端保存了文件。"
    payload = json.loads(request.call_args.args[0].data)
    messages = payload["messages"]
    assert len(messages) == 1 and messages[0]["content"].endswith(RIGHT)
    assert LEFT.source not in messages[0]["content"]


def test_speculative_continuation_never_falls_back_or_reuses_an_echo(engine):
    engine.runtime = TranslationRuntime("Vulkan0", "Example", 33, 33)
    request = engine.server._http.open = Mock(return_value=complete(PREFIX))
    with pytest.raises(RuntimeError, match="continuation"):
        engine.translate(RIGHT, continuation=LEFT, speculative=True)
    assert request.call_count == 1


@pytest.mark.parametrize("right", [
    "и он ответил через семь секунд.", "Спустя три минуты задание завершилось.",
    "а время ожидания не более двух минут.", "и x ≤ 10.", "и как минимум один вариант останется.",
    "но значение было меньше трёх.", "и сумма равна восьми.", "тут x = y.",
    "что доступ запрещён.", "где вход запрещен.", "и это разрешается правилами.",
    "сначала запускаем сервер, затем клиент.", "во-первых, запускают сервер.",
])
def test_sensitive_relations_keep_their_own_prompt_even_if_a_link_is_offered(engine, right):
    request = engine.server._http.open = Mock(side_effect=[complete(), complete()])
    assert engine.prefill(right, "", continuation=LEFT)
    assert engine.translate(right, continuation=LEFT) == FINAL
    for call in request.call_args_list:
        messages = json.loads(call.args[0].data)["messages"]
        assert len(messages) == 1 and messages[0]["content"].endswith(right)
        assert LEFT.source not in messages[0]["content"]


@pytest.mark.parametrize(("amount", "other"), [
    ("три", "пять"), ("3", "5"), ("двенадцать", "5"), ("пять", "семьдесят"),
])
def test_separate_quantities_are_not_combined_with_a_previous_answer(amount, other):
    prior = Continuation(f"Мы сохранили {amount} строки,", "保留了三行，")
    assert not prior.accepts(f"а столбцов было {other}.")
    assert prior.accepts("а столбцы теперь скрыты.")
    assert Continuation("Мы сохранили все строки,", "保留了所有行，").accepts(f"а столбцов было {other}.")


@pytest.mark.parametrize("prior", [
    Continuation("Сервер ответил,", PREFIX),
    Continuation(LEFT.source, "X"),
    Continuation(LEFT.source.rstrip(",") + "?", PREFIX),
    Continuation(LEFT.source, "同步成功。"),
    Continuation(LEFT.source, "太长" * 40),
])
def test_no_anchor_for_unrelated_or_unbounded_input(engine, prior):
    request = engine.server._http.open = Mock(return_value=complete("已保存。"))
    assert engine.translate(RIGHT, continuation=prior) == "已保存。"
    assert len(json.loads(request.call_args.args[0].data)["messages"]) == 1
    assert not LEFT.accepts("я" * 240)


def test_error_propagation_probe_counts_actual_continuations_and_changed_meaning(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).parents[1] / "benchmarks"))
    import verify_translation_links as links

    left, right, good, bad, rule, hazard = links.CASES[2]
    monkeypatch.setattr(links, "CASES", ((left, right, good, bad, rule, hazard),))
    t = links.MeasuredTranslator(Path(__file__), Path(__file__))
    t.runtime = TranslationRuntime("cpu")
    t.prepare = Mock()
    reply = "如果有足够的内存。"
    t.server.request = Mock(side_effect=[
        json.loads(complete(text).read()) for text in (reply, good + reply, bad + "内存不足。")
    ])
    report = links.probe(t)
    assert report["attempts"] == report["accepted"] == 2
    assert report["correct"] == report["standalone"] == 1
    assert report["incorrect"] == 0 and report["new_errors"] == [1]
