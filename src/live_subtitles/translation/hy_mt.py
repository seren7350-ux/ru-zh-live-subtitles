"""Local GGUF translation through one persistent llama.cpp process."""
from __future__ import annotations

import json
import os
import re
import subprocess
import threading
import time
from pathlib import Path
from typing import Callable

from .devices import Adapter, DEVICE_ENV, Reason, TranslationRuntime, device_override, probe
from .llama_server import LlamaServer, OffloadUnconfirmed
from ..diagnostic_logging import diagnostic_logger
from .base import TranslationMetrics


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


def _terminology(entries: object) -> dict[str, str]:
    if not isinstance(entries, dict) or len(entries) > 256:
        raise ValueError("Expected a Russian to Chinese terminology dictionary.")
    terms = {}
    for key, value in entries.items():
        for item in (key, value):
            if (not isinstance(item, str) or not 0 < len(item.strip()) <= 160
                    or re.search(r"[\0\r\n\ud800-\udfff]", item)):
                raise ValueError("Invalid terminology entry.")
        terms[key.strip()] = value.strip()
    return terms


class HyTranslator:
    engine = "hy-mt3"

    def __init__(self, executable: Path, model: Path, *, threads: int = 4,
                 glossary: Path | None = None, mode: str = "auto",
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
        self.server = LlamaServer(self.executable, self.model, threads)
        self._state_lock = threading.Lock()
        self._closed = False
        self.runtime: TranslationRuntime | None = None
        self._cpu_reason: Reason | None = None
        self._terms: dict[str, str] = {}
        if glossary is not None:
            try:
                entries = json.loads(glossary.read_text(encoding="utf-8-sig"))
            except RecursionError as exc:
                raise ValueError("Invalid terminology dictionary nesting.") from exc
            self._terms = {k.casefold(): v for k, v in _terminology(entries).items()}
        names = sorted(self._terms, key=len, reverse=True)
        self._matches = (re.compile(r"(?<!\w)(?:" + "|".join(map(re.escape, names)) + r")(?!\w)", re.I)
                         if names else None)

    @property
    def glossary_phrases(self) -> tuple[str, ...]:
        return tuple(self._terms)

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
        self._publish(status)
        return self.total_load_seconds

    def _complete(self, payload: dict, speculative: bool) -> tuple[str, str]:
        """Recover a confirmed cue once if its server disconnects."""
        path = "/v1/chat/completions"
        retry = not speculative
        while True:
            self._require_open()
            try:
                response = self.server.request(path, payload, timeout=5 if speculative else 60)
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

    def translate(self, source: str, *, previous: str = "", terms: dict | None = None, speculative: bool = False) -> str:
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
        if terms is not None:
            terms = _terminology(terms)
        elif self._matches:
            terms = {m.group(): self._terms[m.group().casefold()] for m in self._matches.finditer(source)
                     if m.group().casefold() in self._terms}
        prefix = ""
        if previous:
            prefix += "参考上文：\n" + previous[-320:] + "\n\n"
        if terms:
            prefix += "参考下面的翻译：\n" + "\n".join(f"{k} 翻译成 {v}" for k,v in terms.items()) + "\n\n"
        language = "" if self.actual_device == "cpu" else "俄语"
        prompt = prefix + f"将以下{language}文本翻译为中文，注意只需要输出翻译后的结果，不要额外解释：\n\n" + source
        payload = {
            "model": self.model.name, "messages": [{"role": "user", "content": prompt}],
            "temperature": 0, "seed": 19, "max_tokens": 256, "repeat_penalty": 1.05,
            "chat_template_kwargs": {"enable_thinking": False},
        }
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
        with self._state_lock:
            self._require_open()
            self.last_metrics = TranslationMetrics(0., self.total_load_seconds, self.total_load_seconds,
                time.perf_counter()-start, len(source), len(text), self.actual_device, self.dtype, 0,
                self.last_metrics is None)
        return text

    def close(self) -> None:
        with self._state_lock:
            self._closed = True
            self.runtime = None
        self.server.close()
