"""Recognize identical VAD segments with GigaAM v3 or the native stateful v4 decoder."""
import argparse
import hashlib
import json
import time
from pathlib import Path

from reference_v3 import GigaAMOnnxRecognizer
from reference_stream import GigaAMStream
from reference_boundaries import VadSegmenter
from live_subtitles.realtime.upstream_segments import UpstreamSegmenter
from live_subtitles.realtime.vad_model import SileroOnnxVad
from replay_lecture import blocks, read_lecture, words, word_edits


def recognize(model, audio):
    if isinstance(model, GigaAMOnnxRecognizer):
        return model.transcribe_samples(audio, 16000)
    model.reset()
    result = []
    for offset in range(0, len(audio), 10240):
        result.extend(model.accept(audio[offset:offset + 10240]).words or ())
    result.extend(model.finish().words or ())
    return " ".join(w.text for w in result)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("model", type=Path)
    parser.add_argument("lecture", type=Path)
    parser.add_argument("report", type=Path)
    parser.add_argument("--name", default="savvateev")
    parser.add_argument("--v3", action="store_true")
    parser.add_argument("--upstream-endpoints", action="store_true")
    args = parser.parse_args()
    if args.report.exists():
        parser.error("Report already exists.")
    audio, reference = read_lecture(args.lecture, args.name)
    model = (GigaAMOnnxRecognizer(int8_directory=args.model) if args.v3
             else GigaAMStream(args.model))
    model.prepare()
    vad = SileroOnnxVad()
    vad.prepare()
    splitter = UpstreamSegmenter() if args.upstream_endpoints else VadSegmenter()
    cuts = []
    for offset, block, valid in blocks(audio):
        cuts.extend(splitter.process(block, vad.speech_probability(block), offset/16000, valid_samples=valid))
    cuts.extend(splitter.flush())
    wall = time.perf_counter()
    cpu = time.process_time()
    rows = []
    fingerprint = hashlib.sha256()
    for segment in cuts:
        fingerprint.update(segment.samples.tobytes())
        rows.append(dict(start=segment.start_sample, end=segment.end_sample,
                         text=recognize(model, segment.samples)))
    elapsed = time.perf_counter() - wall
    cpu_seconds = time.process_time() - cpu
    ref = words(reference)
    edits = word_edits(ref, words(" ".join(row["text"] for row in rows)))
    result = dict(model=args.model.name, lecture=args.name, reference_words=len(ref), edits=edits,
                  wer=edits/len(ref), audio_seconds=len(audio)/16000, wall_seconds=elapsed,
                  cpu_seconds=cpu_seconds, endpoint=type(splitter).__name__,
                  input_sha256=fingerprint.hexdigest(), segments=rows)
    with args.report.open("x", encoding="utf8") as stream:
        json.dump(result, stream, indent=2, ensure_ascii=False)
    print(args.name, args.model.name, edits, len(ref), elapsed, flush=True)


if __name__ == "__main__":
    main()
