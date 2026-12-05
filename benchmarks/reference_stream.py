"""Stateful GigaAM-v4 RNNT with a local streaming ONNX export."""
from __future__ import annotations

import time
from pathlib import Path

import numpy as np


class GigaAMStream:
    def __init__(self, directory: Path, threads: int = 4):
        self.directory = directory
        self.threads = threads
        self.engine = None
        self.model_load_seconds = 0.0
        self.model_load_count = 0

    def prepare(self):
        if self.engine is not None:
            return
        import torch
        import onnxruntime as ort
        from gigaam.onnx_utils import OnnxGigaAMStreaming, load_onnx

        start = time.perf_counter()
        torch.set_num_threads(self.threads)
        options = ort.SessionOptions()
        options.intra_op_num_threads = self.threads
        options.inter_op_num_threads = 1
        options.add_session_config_entry("session.intra_op.allow_spinning", "0")
        options.add_session_config_entry("session.inter_op.allow_spinning", "0")

        def local_session(path):
            return ort.InferenceSession(str(path), sess_options=options, providers=["CPUExecutionProvider"])

        sessions, cfg = load_onnx(self.directory, session_factory=local_session)
        # A packaged E2E-only export omits the unused unpunctuated output head.
        if "raw" in cfg.heads:
            del cfg.heads["raw"], cfg.decodings["raw"], sessions["heads"]["raw"]
        self.engine = OnnxGigaAMStreaming(cfg, sessions, future_context_ms=640, word_timestamps=True)
        self.model_load_seconds = time.perf_counter() - start
        self.model_load_count += 1

    def reset(self):
        self.engine.reset_state()

    def accept(self, audio: np.ndarray):
        import torch
        # Capture blocks are immutable. Torch requires a writable backing array.
        tensor = torch.from_numpy(np.array(audio, dtype=np.float32, copy=True))
        return self.engine.transcribe_partial(tensor)["e2e"]

    def finish(self):
        return self.engine.flush()["e2e"]
