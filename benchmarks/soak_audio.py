"""Replay a local FLEURS manifest through the Windows live VAD path at CPU speed.

The simulated sounddevice feeds 512-frame callbacks as queue space permits.
Worker, segmenter, ONNX inference, counters and shutdown are the production code.
"""

from __future__ import annotations

import argparse
import ctypes
from ctypes import wintypes
import json
from pathlib import Path
import time
from types import SimpleNamespace

import numpy as np
import soundfile as sf

from live_subtitles.realtime.live_vad import LiveVadSession
from live_subtitles.realtime.vad_model import CHUNK_SAMPLES, SAMPLE_RATE


def working_set_mib(handle=-1, *, peak=False) -> float:
    class MemoryCounters(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("page_faults", wintypes.DWORD),
                    ("peak_working_set", ctypes.c_size_t), ("working_set", ctypes.c_size_t),
                    ("other", ctypes.c_size_t * 6)]

    counters = MemoryCounters()
    counters.cb = ctypes.sizeof(counters)
    if not ctypes.windll.psapi.GetProcessMemoryInfo(
        wintypes.HANDLE(handle), ctypes.byref(counters), counters.cb
    ):
        raise ctypes.WinError()
    return (counters.peak_working_set if peak else counters.working_set) / (1024 * 1024)


class ReplayDevice:
    """A single 16-kHz input; pump() is driven by LiveVadSession's polling loop."""

    default = SimpleNamespace(device=(0, -1))

    def query_devices(self):
        return [dict(name="FLEURS replay", max_input_channels=1, default_samplerate=SAMPLE_RATE)]

    def check_input_settings(self, **settings):
        assert settings["samplerate"] == SAMPLE_RATE and settings["channels"] == 1

    def InputStream(self, **settings):
        self.callback = settings["callback"]
        return self

    def start(self):
        pass

    def stop(self):
        pass

    def close(self):
        pass


def soak(manifest: Path, minutes: int, retain: bool) -> dict:
    if minutes < 1:
        raise ValueError("minutes must be positive")
    clips = []
    for row in json.loads(manifest.read_text("utf-8"))["samples"]:
        audio, rate = sf.read(manifest.parent / row["file"], dtype="float32")
        if rate != SAMPLE_RATE or audio.ndim != 1:
            raise ValueError("Expected 16 kHz mono audio")
        clips.append(audio)
    source = np.concatenate(clips)
    # Pad once at the seam, then replay the fixed audio from memory.
    frames = np.pad(source, (0, -len(source) % CHUNK_SAMPLES)).reshape(-1, CHUNK_SAMPLES, 1)
    device = ReplayDevice()
    count = round(minutes * 60 * SAMPLE_RATE / CHUNK_SAMPLES)
    checkpoints = []
    produced = 0
    emitted_bytes = 0
    interval = round(5 * 60 * SAMPLE_RATE / CHUNK_SAMPLES)

    def observe(index, segment):
        nonlocal emitted_bytes
        emitted_bytes += segment.samples.nbytes

    def pump(_poll_seconds):
        nonlocal produced
        # A fast disk source can outrun even an empty VAD. Pace the synthetic
        # source; the real microphone callback still uses its nonblocking put.
        if session._audio_queue.qsize() > 128:
            time.sleep(0.002)
            return
        for _ in range(min(64, count - produced)):
            device.callback(frames[produced % len(frames)], CHUNK_SAMPLES, None, None)
            produced += 1
            if produced % interval == 0:
                checkpoints.append(dict(minutes=produced * .032 / 60, rss_mib=working_set_mib()))
        if produced == count:
            session.request_stop("end of audio")

    session = LiveVadSession(
        retain_segments=retain, on_segment=observe, sounddevice_module=device, sleeper=pump
    )
    started = time.perf_counter()
    result = session.run()
    metrics = result.metrics
    if not (result.succeeded and metrics.captured_blocks == metrics.processed_blocks == count
            and metrics.sequence_gaps == metrics.dropped_blocks == metrics.queue_final_depth == 0
            and metrics.microphone_closed and metrics.worker_exited):
        raise RuntimeError(f"Incomplete replay: {result.errors}, {metrics}")
    return dict(minutes=minutes, seconds_elapsed=round(time.perf_counter() - started, 2),
                blocks=count, gaps=metrics.sequence_gaps, drops=metrics.dropped_blocks,
                queue_high_watermark=metrics.queue_high_watermark, queue_capacity=metrics.queue_capacity,
                segments=metrics.detected_segments, forced=metrics.forced_segments,
                worker_exited=metrics.worker_exited, microphone_closed=metrics.microphone_closed,
                emitted_pcm_bytes=emitted_bytes, retained_segments=len(result.segments),
                retained_pcm_bytes=sum(s.samples.nbytes for s in result.segments),
                rss_checkpoints=checkpoints)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--minutes", type=int, default=90)
    parser.add_argument("--retain", action="store_true")
    args = parser.parse_args()
    print(json.dumps(soak(args.manifest, args.minutes, args.retain), indent=2))
