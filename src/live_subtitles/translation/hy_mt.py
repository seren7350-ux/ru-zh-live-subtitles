"""Local GGUF translation through one persistent llama.cpp process."""
from __future__ import annotations

import os
import re
import subprocess
import threading
import time
from pathlib import Path
from typing import Callable

from .devices import Adapter, DEVICE_ENV, Reason, TranslationRuntime, device_override, probe
from .llama_server import LlamaServer, OffloadUnconfirmed, cpu_threads
from .streaming import Continuation, first_clause
from ..diagnostic_logging import diagnostic_logger
from .base import TranslationMetrics
from .terminology import LessonContext, Terminology, dictionary, read


_REPEATED_UNIT = re.compile(r"(.{1,12}?)\1{5,}", re.DOTALL)
_HAN_OR_PUNCTUATION = re.compile(r"[\u3400-\u9fff，。！？、；：…,.!?]")


def _has_translation_loop(text: str, source: str) -> bool:
    for match in _REPEATED_UNIT.finditer(text):
        span = match.group()
        if (len(span) >= 12 and (len(span) * 2 >= len(text) or len(span) >= 40)
                and _HAN_OR_PUNCTUATION.search(match[1])
                and not any(character.isdigit() for character in match[1])
                and span not in source):
            return True
    return False


def _completion(response) -> tuple[str, str]:
    choices = response.get("choices") if isinstance(response, dict) else None
    if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
        raise RuntimeError("Local translator returned no completion.")
    choice = choices[0]
    message = choice.get("message")
    text = message.get("content") if isinstance(message, dict) else None
    if not isinstance(text, str) or not text.strip():
        raise RuntimeError("Local translator returned an empty completion.")
    if re.search(r"[\0\ud800-\udfff]", text):
        raise RuntimeError("Local translator returned invalid subtitle text.")
    reason = choice.get("finish_reason")
    if reason not in ("stop", "length"):
        raise RuntimeError("Local translator did not finish the completion.")
    return text.strip(), reason


class HyTranslator:
    engine = "hy-mt3"

    def __init__(self, executable: Path, model: Path, *, threads: int | None = None,
                 glossary: Path | None = None, extensions: Path | None = None,
                 mode: str = "auto", cpu_prompt_cache: bool = False,
                 on_runtime: Callable[[TranslationRuntime], None] | None = None):
        self.executable = executable.resolve(strict=True)
        self.model = model.resolve(strict=True)
        self.mode = mode
        self.on_runtime = on_runtime
        self.model_name = self.model.name
        self.dtype = self.model.stem.split("-")[-1]
        self.model_load_count = self.tokenizer_load_count = 0
        self.total_load_seconds = 0.
        self.last_metrics: TranslationMetrics | None = None
        self.server = LlamaServer(self.executable, self.model, cpu_threads() if threads is None else threads,
                                  cpu_prompt_cache=cpu_prompt_cache)
        self._state_lock = threading.Lock()
        self._closed = False
        self.runtime: TranslationRuntime | None = None
        self._cpu_reason: Reason | None = None
        self.terminology = Terminology(read(glossary) if glossary else {},
                                       read(extensions) if extensions else None)
        self.lesson: LessonContext | None = None
        self.last_terms_ms = 0.
        self._prefill_disabled = False
        self._stream_disabled = False

    @property
    def glossary_phrases(self) -> tuple[str, ...]:
        return self.terminology.phrases

    @property
    def prediction_key(self) -> tuple:
        """A new profile, lesson snapshot or backend invalidates any in-flight draft."""
        return self.terminology, self.lesson, self.model_load_count, self.actual_device, self.server.running

    @property
    def actual_device(self) -> str:
        # CPU also disables speculative translation while recovering.
        runtime = self.runtime
        return runtime.device if runtime and runtime.accelerated else "cpu"

    def _require_open(self) -> None:
        if self._closed:
            raise RuntimeError("Local translator is closed.")

    def _publish(self, status: TranslationRuntime) -> None:
        with self._state_lock:
            self._require_open()
            if self.runtime == status:
                return
            self.runtime = status
        # The IPC callback may block. Never make closing the server wait for it.
        if self.on_runtime is not None and not self._closed:
            self.on_runtime(status)

    def poll_runtime(self) -> None:
        """Invalidate a dead server between cues. Only the translation worker publishes state."""
        runtime = self.runtime
        if runtime and runtime.device and not self.server.running:
            self._publish(TranslationRuntime(""))
            self.server.stop()

    def prepare(self) -> float:
        self._require_open()
        if self.server.running:
            return self.total_load_seconds
        runtime = self.runtime
        if runtime and runtime.device:
            self._publish(TranslationRuntime(""))
        self.server.stop()
        started = time.perf_counter()
        env = os.environ.copy()
        mode = device_override(env.get(DEVICE_ENV)) or self.mode
        target = self._cpu_reason or probe(self.executable, env, mode)
        self._require_open()
        try:
            status = self.server.start(env, target)
        except (OSError, subprocess.SubprocessError, RuntimeError, ValueError) as exc:
            self._require_open()
            if not isinstance(target, Adapter):
                raise
            self._cpu_reason = (Reason.UNCONFIRMED if isinstance(exc, OffloadUnconfirmed)
                                else Reason.START_FAILED)
            diagnostic_logger().warning("Vulkan startup failed, switching to CPU (%s).", self._cpu_reason.value)
            status = self.server.start(env, self._cpu_reason)
        self.total_load_seconds = time.perf_counter() - started
        self.tokenizer_load_count += 1
        self.model_load_count += 1
        self._prefill_disabled = False
        self._stream_disabled = False
        self._publish(status)
        return self.total_load_seconds

    def _complete(self, payload: dict, speculative: bool, *,
                  observe: Callable[[str], None] | None = None) -> tuple[str, str]:
        """Recover a confirmed cue once if its server disconnects."""
        path = "/v1/chat/completions"
        retry = not speculative
        while True:
            self._require_open()
            try:
                if observe is None:
                    response = self.server.request(path, payload, timeout=5 if speculative else 60)
                else:
                    # Only the first attempt can expose a prefix. A retry,
                    # including recovery after a disconnect, is always atomic.
                    callback, observe = observe, None
                    try:
                        response = self.server.request(path, payload, observe=callback)
                    except ValueError:
                        self._stream_disabled = True
                        diagnostic_logger().warning("Invalid translation stream. Retrying without streaming.")
                        response = self.server.request(path, payload)
                self._require_open()
                return _completion(response)
            except OSError as exc:
                self._require_open()
                cause = getattr(exc, "reason", exc)
                # The five-second prediction budget is much shorter than the
                # confirmed request timeout. A live server may still be busy.
                if speculative and isinstance(cause, TimeoutError) and self.server.running:
                    diagnostic_logger().warning("GPU pretranslation timed out. Discarding prediction.")
                    raise
                accelerated = self.actual_device != "cpu"
                if accelerated:
                    self._cpu_reason = Reason.DISCONNECTED
                self._publish(TranslationRuntime("", reason=self._cpu_reason))
                self.server.stop()
                # A reset can lose a cue on either backend. Do not double a
                # CPU timeout or retry speculation while speech is arriving.
                disconnected = isinstance(cause, ConnectionError)
                if not retry or not (accelerated or disconnected):
                    raise
                retry = False
                self.prepare()

    def uses_background(self, source: str, previous: str) -> bool:
        return self.terminology.refers_back(source, previous)

    def _prompt(self, source: str, previous: str, terms: dict[str, str], *, raw_source: str | None = None) -> str:
        hints = "\n".join(f"{k} 翻译成 {v}" for k, v in terms.items())
        # Use the same word count as SegmentProcessor, even when a spoken
        # alias expands or contracts in the text sent to the model.
        original = source if raw_source is None else raw_source
        # Two successive questions in a plain prompt can both be translated
        # again. Keep the referent, but delimit just the new question.
        if (self.uses_background(original, previous)
                or previous.endswith("?") and original.endswith("?")):
            # Hy-MT3 structured background separates the referent from the
            # text to translate. A plain prefix can repeat the entire last cue.
            background = previous[-320:] + ("\n" + hints if hints else "")
            return (f"【背景信息】\n{background}\n\n"
                    f"请结合背景信息将以下文本翻译为中文。\n\n【待翻译文本】\n{source}")
        prefix = "参考上文：\n" + previous[-320:] + "\n\n" if previous else ""
        if terms:
            prefix += f"参考下面的翻译：\n{hints}\n\n"
        language = "" if self.actual_device == "cpu" else "俄语"
        return prefix + f"将以下{language}文本翻译为中文，注意只需要输出翻译后的结果，不要额外解释：\n\n" + source

    def _payload(self, source: str, previous: str, terms: dict | None,
                 started: float | None = None) -> tuple[str, dict]:
        raw_source = source
        if terms is None:
            plan = self.terminology.plan(source, previous=previous, lesson=self.lesson)
            source = plan.source
            terms = dict(plan.hints)
        else:
            terms = dictionary(terms)
        if started is not None:
            self.last_terms_ms = (time.perf_counter() - started) * 1000.
        prompt = self._prompt(source, previous, terms, raw_source=raw_source)
        return source, {
            "model": self.model.name, "messages": [{"role": "user", "content": prompt}],
            "temperature": 0, "seed": 19, "max_tokens": 256, "repeat_penalty": 1.05,
            "chat_template_kwargs": {"enable_thinking": False},
        }

    def prefill(self, source: str, previous: str, *, continuation: Continuation | None = None) -> bool:
        """Warm the CPU slot only. No generated text or completion is ever reused.

        llama.cpp compares actual template tokens on the next request. Changed
        terms, punctuation or background invalidate the differing suffix.
        """
        if (self._closed or self._prefill_disabled or not self.server.running
                or not self.runtime or self.runtime.device != "cpu" or not 0 < len(source) <= 180):
            return False
        try:
            if continuation and continuation.accepts(source):
                # The assistant prefix belongs after the completed user
                # message. Avoid repeatedly encoding it while Russian grows.
                source, previous = continuation.source + " " + source, ""
            _, payload = self._payload(source, previous, None)
            if len(payload["messages"][0]["content"]) > 224:
                return False
            # A single token comes from the final prompt logits. Do not run
            # a speculative decode loop or let a warm-up restart the server.
            self.server.request("/v1/chat/completions", dict(payload, max_tokens=1, cache_prompt=True), timeout=4)
        except (OSError, RuntimeError, ValueError, KeyError):
            self._prefill_disabled = True
            diagnostic_logger().warning("Disabling CPU prefill until the next server start.")
            return False
        return True

    def _continue(self, source: str, prior: Continuation, speculative: bool, started: float) -> str:
        # Preserve both sides of a soft clause boundary in the same prompt.
        # Never forward the assistant echo or a partial continuation to the UI.
        _, payload = self._payload(prior.source + " " + source, "", None, started)
        payload["messages"].append({"role": "assistant", "content": prior.target})
        try:
            text, reason = self._complete(payload, speculative)
        except (ValueError, RuntimeError):
            self._require_open()
            return ""
        suffix = prior.suffix(text)
        return suffix if reason == "stop" and not _has_translation_loop(suffix, source) else ""

    def translate(self, source: str, *, previous: str = "", terms: dict | None = None,
                  speculative: bool = False, on_clause: Callable[[str], None] | None = None,
                  continuation: Continuation | None = None) -> str:
        if not source.strip():
            raise ValueError("Translation requires non-empty Russian text.")
        if len(source) > 2000:
            raise ValueError("Russian subtitle exceeds the input limit.")
        self._require_open()
        if speculative:
            # Do not start a cold backend or submit a five-second draft to CPU.
            self.poll_runtime()
            if self.actual_device == "cpu" or not self.server.running:
                raise RuntimeError("Pretranslation requires an active GPU.")
        else:
            self.prepare()
        start = time.perf_counter()
        text = ""
        if continuation and terms is None and continuation.accepts(source):
            text = self._continue(source, continuation, speculative, start)
            if not text and speculative:
                raise RuntimeError("Discarding incomplete continuation.")
        if not text:
            text = self._translate_one(source, previous, terms, speculative, on_clause, start)
        with self._state_lock:
            self._require_open()
            self.last_metrics = TranslationMetrics(0., self.total_load_seconds, self.total_load_seconds,
                time.perf_counter()-start, len(source), len(text), self.actual_device, self.dtype, 0,
                self.last_metrics is None)
        return text

    def _translate_one(self, source: str, previous: str, terms: dict | None, speculative: bool,
                       on_clause: Callable[[str], None] | None, start: float) -> str:
        source, payload = self._payload(source, previous, terms, start)
        if (on_clause is not None and not self._stream_disabled and not speculative
                and self.actual_device == "cpu"):
            def observe(partial: str) -> None:
                nonlocal on_clause
                if on_clause is None:
                    return
                prefix = first_clause(partial)
                if prefix and not _has_translation_loop(partial, source):
                    publish, on_clause = on_clause, None
                    try:
                        publish(prefix)
                    except Exception:
                        # Display transport errors must not look like a
                        # disconnect from llama.cpp or invalidate the result.
                        self._stream_disabled = True
                        diagnostic_logger().warning("Disabling early captions after a delivery failure.")

            text, reason = self._complete(payload, False, observe=observe)
        else:
            text, reason = self._complete(payload, speculative)
        if _has_translation_loop(text, source):
            if speculative:
                raise RuntimeError("Discarding repetitive pretranslation.")
            diagnostic_logger().warning("Retrying repetitive translation; output_characters=%d", len(text))
            retry = dict(payload, repeat_penalty=1.25, repeat_last_n=128)
            text, reason = self._complete(retry, False)
            if _has_translation_loop(text, source):
                raise RuntimeError("Local translator repeated the output after one retry.")
        if reason == "length":
            raise RuntimeError("Local translation exceeded its output limit.")
        return text

    def close(self) -> None:
        with self._state_lock:
            self._closed = True
            self.runtime = None
        self.server.close()
