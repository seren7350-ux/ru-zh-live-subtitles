"""One local llama.cpp child, its HTTP connection and verified layer placement."""
from __future__ import annotations

from collections.abc import Callable
from http.client import HTTPException
import json
import os
from pathlib import Path
import re
import secrets
import socket
import subprocess
import threading
import time
from typing import BinaryIO, TYPE_CHECKING
import urllib.error
import urllib.request

from .devices import Adapter, HIDDEN, Reason, TranslationRuntime, backend_environment
from .streaming import chat_completion
from ..diagnostic_logging import diagnostic_logger

if TYPE_CHECKING:
    from ..windows_job import ChildProcessJob


def _available_cpus() -> int:
    """Count processors available to this worker, respecting a restricted affinity."""
    if os.name == "nt":
        import ctypes

        process, system = ctypes.c_size_t(), ctypes.c_size_t()
        try:
            # The pseudo-handle for the current process needs no CloseHandle.
            if ctypes.windll.kernel32.GetProcessAffinityMask(
                ctypes.c_void_p(-1), ctypes.byref(process), ctypes.byref(system)
            ) and process.value:
                return process.value.bit_count()
        except OSError:
            pass
    else:
        affinity = getattr(os, "sched_getaffinity", None)
        if affinity is not None:
            try:
                return len(affinity(0))
            except OSError:
                pass
    return 4


def cpu_threads() -> int:
    # Leave room for RNNT, capture and the foreground application. Avoid
    # scaling with the whole machine on large or SMT-heavy hosts.
    available = _available_cpus()
    return 8 if available >= 16 else max(1, min(4, available))


class OffloadUnconfirmed(RuntimeError):
    """The service answered, but did not confirm the requested GPU."""


class Placement:
    """Drain the child's pipe throughout its life, retaining only placement facts."""

    _layers = re.compile(rb"load_tensors:\s+offloaded (\d+)/(\d+) layers to GPU\b")
    _buffer = re.compile(rb"load_tensors:\s+(Vulkan\d+) model buffer size\s*=\s*([\d.]+) MiB")

    def __init__(self, adapter: Adapter):
        self.adapter = adapter
        self.ready = threading.Event()
        self.result: TranslationRuntime | None = None

    def read(self, stream: BinaryIO) -> None:
        layers = total = 0
        matched = False
        try:
            with stream:
                # Avoid buffering arbitrary long lines, prompts or complete logs.
                while line := stream.readline(4096):
                    if self.ready.is_set():
                        continue
                    if match := self._layers.search(line):
                        layers, total = map(int, match.groups())
                    if match := self._buffer.search(line):
                        matched = (match[1].decode("ascii") == self.adapter.device and float(match[2]) > 0)
                    if matched and 0 < layers <= total:
                        self.result = TranslationRuntime(self.adapter.device, self.adapter.name, layers, total)
                        self.ready.set()
                    elif b"server_run_i: model loaded" in line:
                        self.ready.set()
        except (OSError, ValueError):
            # If the reader fails before confirmation, start() closes the child.
            pass
        finally:
            self.ready.set()

    def confirmed(self) -> TranslationRuntime:
        if not self.ready.wait(1) or self.result is None:
            raise OffloadUnconfirmed("The server did not confirm GPU layer placement.")
        return self.result


class LlamaServer:
    def __init__(self, executable: Path, model: Path, threads: int, *, cpu_prompt_cache: bool = False):
        self.executable, self.model, self.threads = executable, model, threads
        self._cpu_prompt_cache = cpu_prompt_cache
        self.child: subprocess.Popen[bytes] | None = None
        self._job: ChildProcessJob | None = None
        self._reader: threading.Thread | None = None
        self._key = secrets.token_hex(32)
        self._http = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        self._url = ""
        self._lifecycle = threading.Lock()
        self._closed = False

    @property
    def running(self) -> bool:
        child = self.child
        return child is not None and child.poll() is None

    def request(self, path: str, payload=None, timeout: float = 60, *,
                observe: Callable[[str], None] | None = None):
        if self._closed:
            raise RuntimeError("Local translator is closed.")
        if observe is not None:
            payload = dict(payload, stream=True)
        body = json.dumps(payload, ensure_ascii=False).encode("utf8") if payload is not None else None
        request = urllib.request.Request(self._url + path, data=body, headers={
            "Authorization": "Bearer " + self._key, "Content-Type": "application/json",
        })
        try:
            with self._http.open(request, timeout=timeout) as response:
                if observe is not None:
                    return chat_completion(response, observe)
                return json.load(response)
        except urllib.error.HTTPError as exc:
            exc.close()
            # Input errors (e.g. a single overlong prompt) do not indicate GPU failure.
            if payload is not None and 400 <= exc.code < 500:
                raise RuntimeError(f"Local translator rejected the cue (HTTP {exc.code}).") from exc
            raise
        except HTTPException as exc:
            raise ConnectionError("Incomplete HTTP response from the local translator.") from exc
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            if not self.running:
                raise ConnectionError("Local translator exited during its response.") from exc
            raise ValueError("Local translator returned invalid JSON.") from exc

    def start(self, env: dict[str, str], target: Adapter | Reason) -> TranslationRuntime:
        """Only a verified plugin can reach the GPU path. CPU never inherits it."""
        if self._closed:
            raise RuntimeError("Local translator is closed.")
        child_env = backend_environment(self.executable, env, vulkan=isinstance(target, Adapter))
        child_env["LLAMA_API_KEY"] = self._key
        placement = None
        if isinstance(target, Adapter):
            if target.shared is False:
                child_env.setdefault("GGML_VK_KEEPALIVE", "1")
            options = ["-ngl", "all", "--device", target.device, "--poll", "0", "--load-mode", "none",
                       "--verbosity", "4", "--log-colors", "off"]
            threads = "1"
            placement = Placement(target)
        else:
            options = ["-ngl", "0", "--device", "none"]
            threads = str(self.threads)
        # A glossary or a background prompt displaces the common instruction
        # in the only slot. Keep a small in-memory prompt cache for CPU
        # prefill sessions only. Never inherit the server's large default.
        cache = self._cpu_prompt_cache and placement is None
        if cache:
            options.append("--kv-unified")
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        command = [
            str(self.executable), "--model", str(self.model), "--host", "127.0.0.1", "--port", str(port),
            "--offline", *options, "--threads", threads, "--threads-batch", threads,
            "--cache-ram", "24" if cache else "0", "--parallel", "1", "--ctx-size", "2048", "--jinja",
            "--no-webui",
        ]
        # Close must be able to interrupt the health check and in-flight HTTP.
        # Only creation and registration of the child need to be atomic.
        child = None
        try:
            with self._lifecycle:
                if self._closed or self.child is not None:
                    raise RuntimeError("Local translator is closed or already started.")
                self._url = f"http://127.0.0.1:{port}"
                child = self.child = subprocess.Popen(
                    command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                    stderr=subprocess.PIPE if placement else subprocess.DEVNULL,
                    env=child_env, creationflags=HIDDEN)
                if os.name == "nt":
                    from ..windows_job import ChildProcessJob
                    try:
                        self._job = ChildProcessJob(int(getattr(child, "_handle")))
                    except OSError as exc:
                        if child.poll() is None:
                            diagnostic_logger().warning(
                                "Local translator will use explicit process cleanup (job unavailable: %s).",
                                type(exc).__name__)
                if placement:
                    assert child.stderr is not None
                    reader = threading.Thread(target=placement.read, args=(child.stderr,),
                                              name="llama-placement", daemon=True)
                    reader.start()
                    self._reader = reader
            self._await_health()
            if placement is None:
                assert isinstance(target, Reason)
                status = TranslationRuntime("cpu", reason=target)
            else:
                status = placement.confirmed()
            with self._lifecycle:
                if self._closed or self.child is not child:
                    raise RuntimeError("Local translator is closed.")
                return status
        except BaseException:
            if child is not None:
                self.stop()
            raise

    def _await_health(self) -> None:
        deadline = time.monotonic() + 90
        while time.monotonic() < deadline:
            child = self.child
            if child is None:
                raise RuntimeError("Local translation process stopped during startup.")
            code = child.poll()
            if code is not None:
                raise RuntimeError(f"Local translation process exited during startup (exitcode={code}).")
            try:
                response = self.request("/health", timeout=1)
                if isinstance(response, dict) and response.get("status") == "ok":
                    return
            except (OSError, ValueError):
                pass
            time.sleep(0.1)
        raise TimeoutError("Local translator startup timed out.")

    def close(self) -> None:
        """Permanently reject new children, including recovery from a pending request."""
        with self._lifecycle:
            self._closed = True
        self.stop()

    def stop(self) -> None:
        """Stop the current backend for recovery. Never wait indefinitely on a driver."""
        with self._lifecycle:
            child, self.child = self.child, None
            job, self._job = self._job, None
            reader, self._reader = self._reader, None
        if job is not None:
            job.close()
        if child is not None and child.poll() is None:
            try:
                if job is None:
                    child.terminate()
                child.wait(timeout=1.5)
            except (OSError, subprocess.TimeoutExpired):
                try:
                    child.kill()
                    child.wait(timeout=1.5)
                except (OSError, subprocess.TimeoutExpired):
                    # TimeoutExpired includes the command line. Keep it out of logs.
                    diagnostic_logger().warning("Local translator exit could not be confirmed; pid=%s", child.pid)
        if reader is not None:
            reader.join(timeout=.5)
        elif child is not None and child.stderr is not None:
            child.stderr.close()
