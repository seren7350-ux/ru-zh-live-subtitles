"""Evaluate a continuous Russian lecture against its transcript, or replay it at wall-clock speed.

Development dependencies: pyarrow, numpy and the installed offline subtitle models.
The input is dangrebenkin/long_audio_youtube_lectures at the revision below.
Use PYTHONPATH to choose the application checkout under test.
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
import threading
import time
from dataclasses import asdict
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pyarrow.parquet as pq

from live_subtitles.realtime.live_subtitles import LiveTerminalSession
from live_subtitles.realtime.vad_model import CHUNK_SAMPLES, SAMPLE_RATE, SileroOnnxVad
from live_subtitles.subtitles import SrtSession

REVISION = "a25340ff06f52197571e93bed55435d57f4825ca"
SHA256 = "a74e4be0a6683eae8f46ee18d8c1e868955353016560eb736f64a1b839e57782"


def read_lecture(path, name):
    with path.open("rb") as stream:
        digest = hashlib.sha256()
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
        if digest.hexdigest() != SHA256:
            raise ValueError("Lecture dataset SHA-256 mismatch")
    for batch in pq.ParquetFile(path).iter_batches(batch_size=1, use_threads=False):
        if batch.column("name")[0].as_py() == name:
            audio = batch.column("audio")[0]
            if audio["sampling_rate"].as_py() != SAMPLE_RATE:
                raise ValueError("Expected 16 kHz lecture audio")
            return (audio["array"].values.to_numpy().copy(),
                    batch.column("transcription")[0].as_py())
    raise ValueError(f"Missing lecture {name!r}")


def blocks(samples):
    for offset in range(0, len(samples), CHUNK_SAMPLES):
        block = samples[offset:offset + CHUNK_SAMPLES]
        valid = len(block)
        if valid < CHUNK_SAMPLES:
            block = np.pad(block, (0, CHUNK_SAMPLES - valid))
        yield offset, block, valid


def words(text):
    return re.findall(r"[^\W_]+", text.casefold().replace("ё", "е"))


def word_edits(reference, candidate):
    previous = list(range(len(candidate) + 1))
    for i, a in enumerate(reference, 1):
        current = [i]
        for j, b in enumerate(candidate, 1):
            current.append(min(previous[j] + 1, current[-1] + 1, previous[j - 1] + (a != b)))
        previous = current
    return previous[-1]


class RecordedInput:
    """Feed the real microphone callback, queues and workers from one fixed recording."""

    default = SimpleNamespace(device=(0, 0))

    def __init__(self, samples, *, total_samples=None):
        self.samples = samples
        self.total_samples = len(samples) if total_samples is None else total_samples
        self.stop_event = threading.Event()
        self.finished = threading.Event()

    def query_devices(self):
        return [dict(name="Recorded lecture", max_input_channels=1, default_samplerate=SAMPLE_RATE)]

    def check_input_settings(self, **options):
        assert options["samplerate"] == SAMPLE_RATE and options["channels"] == 1

    def InputStream(self, *, callback, blocksize, **options):
        assert blocksize == CHUNK_SAMPLES
        self.callback = callback
        return self

    def start(self):
        self.thread = threading.Thread(target=self._play)
        self.thread.start()

    def _play(self):
        start = time.perf_counter()
        try:
            for offset in range(0, self.total_samples, CHUNK_SAMPLES):
                count = min(CHUNK_SAMPLES, self.total_samples - offset)
                pos = offset % len(self.samples)
                block = self.samples[pos:pos + count]
                if len(block) < count:
                    block = np.concatenate((block, self.samples[:count - len(block)]))
                if count < CHUNK_SAMPLES:
                    block = np.pad(block, (0, CHUNK_SAMPLES - count))
                deadline = start + (offset + CHUNK_SAMPLES) / SAMPLE_RATE
                if self.stop_event.wait(max(0, deadline - time.perf_counter())):
                    break
                self.callback(block[:, None], CHUNK_SAMPLES, None, None)
        finally:
            self.finished.set()

    def stop(self):
        self.stop_event.set()
        self.thread.join()

    def close(self):
        pass


def replay(samples, pipeline, srt_dir, *, segmenter_factory=None):
    source = RecordedInput(samples)
    srt = SrtSession.create(srt_dir)
    memory = []
    if sys.platform == "win32":
        from soak_audio import working_set_mib
        memory.append(dict(stage="before_model_load", rss_mib=working_set_mib()))

    def publish(row):
        if row.succeeded:
            srt.append(row.index, row.start_seconds, row.end_seconds, row.russian_text, row.chinese_text)
        if memory and (row.index == 1 or row.index % 10 == 0):
            memory.append(dict(stage="result", index=row.index, rss_mib=working_set_mib()))

    def poll(interval):
        if source.finished.wait(interval):
            session.request_stop("end of recording")

    session = LiveTerminalSession(pipeline=pipeline, sounddevice_module=source,
                                  on_result=publish, sleeper=poll)
    if segmenter_factory is not None:
        session.vad_session.segmenter_factory = segmenter_factory
    result = session.run()
    if memory:
        memory.append(dict(stage="after_drain", rss_mib=working_set_mib()))
    capture, subtitles = result.vad.metrics, result.subtitle_metrics
    cues = len(re.findall(r"^\d+\r?\n\d\d:\d\d:", srt.path.read_text(encoding="utf-8"), re.M))
    expected = (len(samples) + CHUNK_SAMPLES - 1) // CHUNK_SAMPLES
    complete = (result.succeeded and capture.microphone_closed and capture.worker_exited
                and subtitles.worker_exited and capture.processed_blocks == expected
                and capture.dropped_blocks == capture.sequence_gaps == 0
                and subtitles.failed_segments == subtitles.skipped_segments == 0
                and cues == subtitles.successful_segments == capture.detected_segments and cues > 0)
    failures = [dict(index=row.index, start=row.start_seconds, end=row.end_seconds,
                     stage=row.error_stage, error=row.error)
                for row in result.subtitles if not row.succeeded]
    return dict(complete=complete, errors=result.errors, srt_cues=cues,
                segment_failures=failures, replay_working_set=memory,
                retained_pcm_bytes=sum(segment.samples.nbytes for segment in result.vad.segments),
                capture=asdict(capture), subtitles=asdict(subtitles), prepare=asdict(result.prepare_metrics))
