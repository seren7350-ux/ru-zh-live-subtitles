"""Local GGUF translation through one persistent llama.cpp process."""
from __future__ import annotations

import hashlib
import json
from http.client import HTTPException
import os
import secrets
import re
import socket
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .windows_job import ChildProcessJob
from ..diagnostic_logging import diagnostic_logger
from .base import TranslationMetrics


_REPEATED_UNIT = re.compile(r"(.{1,12}?)\1{5,}")
_HAN_OR_PUNCTUATION = re.compile(r"[\u3400-\u9fff，。！？、；：…,.!?]")
_VULKAN_SHA256 = "4df64a5f260cf98879faacd521078a29e834537048e01784d6a91fbfc101a741"
_HIDDEN = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _vulkan_device(executable: Path, env: dict[str, str]) -> str | None:
    backend = executable.parent.parent.parent / "accelerators/ggml-vulkan.dll"
    if not backend.is_file() or env.get("RU_ZH_TRANSLATION_DEVICE") == "cpu":
        return None
    with backend.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != _VULKAN_SHA256:
            return None
    env["GGML_BACKEND_PATH"] = str(backend)
    devices = subprocess.run([str(executable), "--list-devices"], env=env, timeout=8,
                             capture_output=True, creationflags=_HIDDEN, check=True)
    # Integrated adapters can report shared system RAM as free VRAM.
    for name, free in re.findall(rb"(Vulkan\d+): NVIDIA [^\r\n]*?, (\d+) MiB free", devices.stdout):
        if int(free) >= 3072:
            return name.decode("ascii")
    return None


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
    reason = choice.get("finish_reason")
    if reason not in ("stop", "length"):
        raise RuntimeError("Local translator did not finish the completion.")
    return text.strip(), reason


def _stream_completion(response, on_prefix):
    text = ""
    reason = None
    for line in response:
        if line.strip() == b"data: [DONE]":
            break
        if not line.startswith(b"data: "):
            continue
        chunk = json.loads(line[6:])
        if not isinstance(chunk, dict) or "error" in chunk:
            raise RuntimeError("Local translator aborted the stream.")
        choices = chunk.get("choices")
        if not choices:
            continue
        if not isinstance(choices, list) or not isinstance(choices[0], dict):
            raise RuntimeError("Invalid local translation stream.")
        choice = choices[0]
        delta = choice.get("delta")
        content = delta.get("content") if isinstance(delta, dict) else None
        if content is not None and not isinstance(content, str):
            raise RuntimeError("Invalid local translation content.")
        text += content or ""
        reason = choice.get("finish_reason") or reason
        # One readable prefix per cue keeps IPC and native text layout bounded.
        if on_prefix and len(re.findall(r"[\u3400-\u9fff]", text)) >= 6:
            on_prefix(text.strip())
            on_prefix = None
    return {"choices": [{"message": {"content": text}, "finish_reason": reason}]}


class HyTranslator:
    engine = "hy-mt3"
    actual_device = "cpu"

    def __init__(self, executable: Path, model: Path, *, threads: int = 4,
                 glossary: Path | None = None):
        self.executable = executable.resolve(strict=True)
        self.model = model.resolve(strict=True)
        self.threads = threads
        self.model_name = self.model.name
        self.dtype = self.model.stem.split("-")[-1]
        self.model_load_count = self.tokenizer_load_count = 0
        self.total_load_seconds = 0.
        self.last_metrics: TranslationMetrics | None = None
        self._job: ChildProcessJob | None = None
        self._terms = {}
        if glossary is not None:
            entries = json.loads(glossary.read_text(encoding="utf8"))
            if not isinstance(entries, dict) or len(entries) > 256:
                raise ValueError("Expected a Russian to Chinese terminology dictionary.")
            for key, value in entries.items():
                if not isinstance(value, str) or not 0 < len(key.strip()) <= 160 or not 0 < len(value.strip()) <= 160:
                    raise ValueError("Invalid terminology entry.")
                self._terms[key.casefold()] = value.strip()
        names = sorted(self._terms, key=len, reverse=True)
        self._matches = (re.compile(r"(?<!\w)(?:" + "|".join(map(re.escape, names)) + r")(?!\w)", re.I)
                         if names else None)
        self._child: subprocess.Popen[bytes] | None = None
        self._cpu_only = False
        self._key = secrets.token_hex(32)
        self._http = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def _request(self, path, payload=None, timeout=60, *, on_prefix=None):
        if on_prefix:
            payload = dict(payload, stream=True)
        body = json.dumps(payload, ensure_ascii=False).encode("utf8") if payload is not None else None
        request = urllib.request.Request(self._url + path, data=body, headers={
            "Authorization": "Bearer " + self._key, "Content-Type": "application/json",
        })
        try:
            with self._http.open(request, timeout=timeout) as response:
                return _stream_completion(response, on_prefix) if on_prefix else json.load(response)
        except HTTPException as exc:
            if payload is not None:
                self.close()
            raise ConnectionError("Incomplete HTTP response from the local translator.") from exc
        except OSError:
            # A timed-out request can leave an otherwise live server stuck on its only slot.
            if payload is not None:
                self.close()
            raise

    def prepare(self):
        if self._child is not None and self._child.poll() is None:
            return self.total_load_seconds
        self.close()
        started = time.perf_counter()
        env = os.environ.copy()
        env.pop("GGML_BACKEND_PATH", None)
        if not self._cpu_only:
            try:
                device = _vulkan_device(self.executable, env)
                if device:
                    # Long gaps between captions can put the discrete GPU to sleep.
                    env.setdefault("GGML_VK_KEEPALIVE", "1")
                    return self._start(started, env, device)
            except (OSError, subprocess.SubprocessError, RuntimeError, ValueError):
                diagnostic_logger().warning("Vulkan unavailable, using CPU translation.")
            self._cpu_only = True
            env.pop("GGML_BACKEND_PATH", None)
        return self._start(started, env, "cpu")

    def _start(self, started, env, device):
        threads = str(self.threads) if device == "cpu" else "1"
        options = (["-ngl", "0"] if device == "cpu" else
                   ["-ngl", "all", "--device", device, "--poll", "0", "--load-mode", "none"])
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        self._url = f"http://127.0.0.1:{port}"
        self._child = subprocess.Popen([
            str(self.executable), "--model", str(self.model), "--host", "127.0.0.1", "--port", str(port),
            "--offline", *options, "--threads", threads, "--threads-batch", threads,
            # Each cue has its own source. Retaining old KV states in host RAM grows with the lecture.
            "--cache-ram", "0",
            "--parallel", "1", "--ctx-size", "2048", "--jinja", "--no-webui", "--api-key", self._key,
        ], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            env=env, creationflags=_HIDDEN)
        try:
            if os.name == "nt":
                from .windows_job import ChildProcessJob
                self._job = ChildProcessJob(self._child)
            deadline = time.monotonic() + 90
            while time.monotonic() < deadline:
                if self._child.poll() is not None:
                    raise RuntimeError(f"Local translation process exited with code {self._child.returncode}.")
                try:
                    if self._request("/health", timeout=1).get("status") == "ok":
                        self.actual_device = device
                        self.total_load_seconds = time.perf_counter() - started
                        self.tokenizer_load_count += 1
                        self.model_load_count += 1
                        return self.total_load_seconds
                except (OSError, urllib.error.URLError):
                    pass
                time.sleep(0.1)
            raise TimeoutError("Local translator startup timed out.")
        except BaseException:
            self.close()
            raise

    def translate(self, source: str, *, previous: str = "", terms: dict | None = None, on_prefix=None) -> str:
        if not source.strip():
            raise ValueError("Translation requires non-empty Russian text.")
        if len(source) > 2000:
            raise ValueError("Russian subtitle exceeds the input limit.")
        self.prepare()
        start = time.perf_counter()
        if terms is None and self._matches:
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
        path = "/v1/chat/completions"
        try:
            response = self._request(path, payload, on_prefix=on_prefix, timeout=5 if on_prefix else 60)
        except OSError:
            if self.actual_device == "cpu":
                raise
            self._cpu_only = True
            self.close()
            # A speculative request can be discarded. Never drop a confirmed cue.
            if on_prefix:
                raise
            self.prepare()
            response = self._request(path, payload)
        text, reason = _completion(response)
        if _has_translation_loop(text, source):
            diagnostic_logger().warning("Retrying repetitive translation; output_characters=%d", len(text))
            retry = dict(payload, repeat_penalty=1.25, repeat_last_n=128)
            text, reason = _completion(self._request(path, retry))
            if _has_translation_loop(text, source):
                raise RuntimeError("Local translator repeated the output after one retry.")
        if reason == "length":
            raise RuntimeError("Local translation exceeded its output limit.")
        self.last_metrics = TranslationMetrics(0., self.total_load_seconds, self.total_load_seconds,
            time.perf_counter()-start, len(source), len(text), self.actual_device, self.dtype, 0, self.last_metrics is None)
        return text

    def close(self):
        proc, self._child = self._child, None
        job, self._job = self._job, None
        if job is not None:
            job.close()
        if proc is not None and proc.poll() is None:
            if job is None:
                proc.terminate()
            try:
                proc.wait(5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
