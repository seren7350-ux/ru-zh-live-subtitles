"""Evaluate the installed model set on aligned FLEURS audio and two continuous lectures."""
import argparse
import hashlib
import json
from pathlib import Path
import time
from unittest.mock import patch

import soundfile as sf
from sacrebleu import corpus_chrf

from compare_asr import words, distance
from replay_lecture import read_lecture, blocks
from live_subtitles.pipeline.unified import UnifiedPipeline
from live_subtitles.realtime.vad_model import SileroOnnxVad
from live_subtitles.realtime.segment_processor import SegmentProcessor
from live_subtitles.realtime.upstream_segments import UpstreamSegmenter


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("assets", "fleurs", "parquet", "report"):
        parser.add_argument(key,type=Path)
    parser.add_argument("--valley-window-blocks", type=int,
                        help="Compare a bounded search window using the unchanged upstream valley scorer.")
    parser.add_argument("--short-only", action="store_true",
                        help="Repeat the aligned short-audio comparison without decoding the lectures again.")
    parser.add_argument("--smart-segments", action="store_true",
                        help="Exercise semantic boundaries and the confirmed-context translation worker.")
    args = parser.parse_args()
    if args.valley_window_blocks is not None and args.valley_window_blocks < 4:
        parser.error("The upstream valley search requires at least four blocks.")
    if args.report.exists():
        parser.error("Choose a new report path.")
    pipeline = UnifiedPipeline(args.assets)
    vad = SileroOnnxVad(args.assets/"vad/silero_vad.onnx")
    vad.prepare()

    def recognize(samples, reference):
        vad.reset()
        segments = pipeline.segmenter(smart_segments=True) if args.smart_segments else pipeline.segmenter()
        items = []
        release_delays = []
        began = time.perf_counter()
        cpu = time.process_time()
        for offset, block, valid in blocks(samples):
            committed = segments.process(block, vad.speech_probability(block), offset/16000,valid_samples=valid)
            items.extend(committed)
            release_delays.extend((offset + valid - item.end_sample) / 16000 for item in committed)
        items.extend(segments.flush())
        elapsed = time.perf_counter()-began
        cpu_seconds = time.process_time()-cpu
        text = " ".join(s.russian_text for s in items)
        ref = words(reference)
        recognized = words(text)
        signature = hashlib.sha256(" ".join(recognized).encode("utf8")).hexdigest()
        return items, dict(audio_seconds=len(samples)/16000, words=len(ref), edits=distance(ref, recognized),
                           recognized_words=len(recognized), recognized_sha256=signature,
                           wall=elapsed,cpu=cpu_seconds, empty=segments.empty_transcripts, segments=len(items),
                           release_wait_seconds=release_delays)

    def translate(items):
        if not args.smart_segments:
            return "".join(pipeline.translate_text(item.russian_text)[0] for item in items)
        # Each sample is independent. Drain every confirmed cue in order,
        # including the same context selection used by the live worker.
        worker = SegmentProcessor(pipeline, queue_size=32, smart_segments=True, join_timeout=120.)
        worker.start()
        try:
            for index, item in enumerate(items, 1):
                worker.enqueue(index, item)
        finally:
            worker.finish()
        results = worker.results
        if worker.fatal_error or len(results) != len(items) or not all(r.succeeded for r in results):
            raise RuntimeError("Not all confirmed translations were delivered.")
        return "".join(result.chinese_text for result in results)

    rows = []
    lectures = {}
    comparison = None
    try:
        if args.valley_window_blocks:
            comparison = patch.object(UpstreamSegmenter, "valley_window_blocks", args.valley_window_blocks)
            comparison.start()
        pipeline.prepare()
        for entry in json.loads((args.fleurs/"manifest.json").read_text("utf8"))["samples"]:
            audio, rate = sf.read(args.fleurs/entry["file"],dtype="float32")
            assert rate == 16000
            items, row = recognize(audio, entry["ru"])
            zh = translate(items)
            rows.append(dict(id=entry["id"], translation=zh, reference=entry["zh"],
                             translation_device=pipeline.translator.actual_device, **row))
        for name in (() if args.short_only else ("savvateev", "zaliznyak")):
            samples, reference = read_lecture(args.parquet,name)
            _, lectures[name] = recognize(samples,reference)
    finally:
        pipeline.close()
        if comparison is not None:
            comparison.stop()
    report = dict(fleurs=rows, cascade_chrf=corpus_chrf([r["translation"] for r in rows],
                  [[r["reference"] for r in rows]]).score, lectures=lectures,
                  valley_window_blocks=args.valley_window_blocks, smart_segments=args.smart_segments)
    with args.report.open("x",encoding="utf8") as out:
        json.dump(report,out,indent=2,ensure_ascii=False)
    print(report["cascade_chrf"],lectures)


if __name__ == "__main__":
    main()
