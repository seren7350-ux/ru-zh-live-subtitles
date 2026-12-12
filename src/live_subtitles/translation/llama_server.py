"""One local llama.cpp child, its HTTP connection and verified layer placement."""
from __future__ import annotations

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

if TYPE_CHECKING:
    from ..windows_job import ChildProcessJob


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
    def __init__(self, executable: Path, model: Path, threads: int):
        self.executable, self.model, self.threads = executable, model, threads
        self.child: subprocess.Popen[bytes] | None = None
        self._job: ChildProcessJob | None = None
        self._reader: threading.Thread | None = None
        self._key = secrets.token_hex(32)
        self._http = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        self._url = ""

    @property
    def running(self) -> bool:
        return self.child is not None and self.child.poll() is None

    def request(self, path: str, payload=None, timeout: float = 60):
        body = json.dumps(payload, ensure_ascii=False).encode("utf8") if payload is not None else None
        request = urllib.request.Request(self._url + path, data=body, headers={
            "Authorization": "Bearer " + self._key, "Content-Type": "application/json",
        })
        try:
            with self._http.open(request, timeout=timeout) as response:
                return json.load(response)
        except urllib.error.HTTPError as exc:
            exc.close()
            # Input errors (e.g. a single overlong prompt) do not indicate GPU failure.
            if payload is not None and 400 <= exc.code < 500:
                raise RuntimeError(f"Local translator rejected the cue (HTTP {exc.code}).") from exc
            raise
        except HTTPException as exc:
            raise ConnectionError("Incomplete HTTP response from the local translator.") from exc

    def start(self, env: dict[str, str], target: Adapter | Reason) -> TranslationRuntime:
        """Only a verified plugin can reach the GPU path. CPU never inherits it."""
        child_env = backend_environment(self.executable, env, vulkan=isinstance(target, Adapter))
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
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        self._url = f"http://127.0.0.1:{port}"
        self.child = subprocess.Popen([
            str(self.executable), "--model", str(self.model), "--host", "127.0.0.1", "--port", str(port),
            "--offline", *options, "--threads", threads, "--threads-batch", threads,
            # Retaining past cues in the server's KV cache grows with the lecture.
            "--cache-ram", "0", "--parallel", "1", "--ctx-size", "2048", "--jinja",
            "--no-webui", "--api-key", self._key,
        ], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE if placement else subprocess.DEVNULL,
            env=child_env, creationflags=HIDDEN)
        try:
            if os.name == "nt":
                from ..windows_job import ChildProcessJob
                self._job = ChildProcessJob(int(getattr(self.child, "_handle")))
            if placement:
                assert self.child.stderr is not None
                reader = threading.Thread(target=placement.read, args=(self.child.stderr,),
                                          name="llama-placement", daemon=True)
                reader.start()
                self._reader = reader
            self._await_health()
            if isinstance(target, Reason):
                return TranslationRuntime("cpu", reason=target)
            assert placement is not None
            return placement.confirmed()
        except BaseException:
            self.close()
            raise

    def _await_health(self) -> None:
        deadline = time.monotonic() + 90
        while time.monotonic() < deadline:
            if not self.running:
                raise RuntimeError("Local translation process exited during startup.")
            try:
                response = self.request("/health", timeout=1)
                if isinstance(response, dict) and response.get("status") == "ok":
                    return
            except (OSError, ValueError):
                pass
            time.sleep(0.1)
        raise TimeoutError("Local translator startup timed out.")

    def close(self) -> None:
        child, self.child = self.child, None
        job, self._job = self._job, None
        reader, self._reader = self._reader, None
        if job is not None:
            job.close()
        if child is not None and child.poll() is None:
            if job is None:
                child.terminate()
            try:
                child.wait(5)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()
        if reader is not None:
            reader.join(timeout=1)
        elif child is not None and child.stderr is not None:
            child.stderr.close()
