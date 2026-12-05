"""Evaluate a continuous Russian lecture against its transcript, or replay it at wall-clock speed.

Development dependencies: pyarrow, numpy and the installed offline subtitle models.
The input is dangrebenkin/long_audio_youtube_lectures at the revision below.
Use PYTHONPATH to choose the application checkout under test.
"""

from __future__ import annotations

import argparse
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

from live_subtitles.audio.wav_io import write_pcm16_mono_wav
from live_subtitles.model_assets import configure_offline_environment
from live_subtitles.pipeline.offline_file import OfflineAudioTranslationPipeline
from live_subtitles.realtime.live_subtitles import LiveTerminalSession
from live_subtitles.realtime.segmenter import VadSegmenter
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


def score_asr(samples, reference, pipeline, scratch):
    vad = SileroOnnxVad()
    vad.prepare()
    pipeline.recognizer.prepare()
    segmenter = VadSegmenter()
    pieces = []
    forced = 0
    asr_time = 0.0

    def recognize(segment):
        nonlocal forced, asr_time
        forced += int(segment.forced_split)
        start = time.perf_counter()
        if getattr(pipeline, "supports_sample_input", False):
            text = pipeline.recognizer.transcribe_samples(segment.samples, SAMPLE_RATE)
        else:
            write_pcm16_mono_wav(scratch, segment.samples)
            text = pipeline.recognizer.transcribe_file(scratch)
        asr_time += time.perf_counter() - start
        pieces.append(text)

    for offset, block, valid in blocks(samples):
        for segment in segmenter.process(block, vad.speech_probability(block),
                                         offset / SAMPLE_RATE, valid_samples=valid):
            recognize(segment)
    for segment in segmenter.flush():
        recognize(segment)
    ref = words(reference)
    edits = word_edits(ref, words(" ".join(pieces)))
    return dict(reference_words=len(ref), edits=edits, wer=edits / len(ref), segments=len(pieces),
                empty=sum(not text.strip() for text in pieces), forced=forced, asr_seconds=asr_time)


class RecordedInput:
    """Feed the real microphone callback, queues and workers from one fixed recording."""

    default = SimpleNamespace(device=(0, 0))

    def __init__(self, samples):
        self.samples = samples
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
            for offset, block, _ in blocks(self.samples):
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


def replay(samples, pipeline, srt_dir):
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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("asr", "live"))
    parser.add_argument("parquet", type=Path)
    parser.add_argument("report", type=Path)
    parser.add_argument("scratch", type=Path, help="New directory for this run's WAV fallback or SRT")
    parser.add_argument("--lecture", default="savvateev")
    parser.add_argument("--seconds", type=float, help="Live replay duration, defaults to the full lecture")
    parser.add_argument("--engine", default="nllb")
    parser.add_argument("--translation-model")
    parser.add_argument("--asr-int8", type=Path, help="Local quantized GigaAM E2E RNNT directory")
    parser.add_argument("--beams", type=int, default=1)
    parser.add_argument("--glossary", type=Path)
    args = parser.parse_args()
    if args.seconds is not None and (args.mode != "live" or args.seconds <= 0):
        parser.error("--seconds is positive and valid only for live replay")
    if args.report.exists():
        parser.error("Choose a new report file")
    def offline_only(event, _args):
        if event in {"socket.connect", "socket.getaddrinfo"}:
            raise RuntimeError(f"Unexpected network access during offline replay: {event}")

    sys.addaudithook(offline_only)
    configure_offline_environment()
    samples, reference = read_lecture(args.parquet, args.lecture)
    if args.seconds:
        samples = samples[:round(args.seconds * SAMPLE_RATE)]
    args.scratch.mkdir(parents=True, exist_ok=False)
    asr_options = ({"asr_backend": "gigaam-v3-e2e-rnnt-int8", "asr_model": str(args.asr_int8)}
                   if args.asr_int8 else {})
    if args.glossary:
        asr_options["glossary"] = args.glossary
    pipeline = OfflineAudioTranslationPipeline(**asr_options, translation_engine=args.engine,
                                               translation_model=args.translation_model,
                                               num_beams=args.beams)
    metrics = (score_asr(samples, reference, pipeline, args.scratch / "segment.wav")
               if args.mode == "asr" else replay(samples, pipeline, args.scratch))
    report = dict(dataset="dangrebenkin/long_audio_youtube_lectures", revision=REVISION,
                  lecture=args.lecture, audio_seconds=len(samples) / SAMPLE_RATE,
                  mode=args.mode, asr_backend=pipeline.asr_backend,
                  engine=args.engine, beams=args.beams,
                  glossary=args.glossary.name if args.glossary else None, **metrics)
    with args.report.open("x", encoding="utf-8") as out:
        json.dump(report, out, ensure_ascii=False, indent=2)
        out.write("\n")
    print(json.dumps(report, ensure_ascii=True))
    if report.get("complete") is False:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
