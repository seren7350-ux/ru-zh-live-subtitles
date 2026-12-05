"""Replay fixed human recordings packet-by-packet with the upstream GigaAM state machine."""
import argparse
import json
import os
import sys
import time
from pathlib import Path

import numpy as np
import soundfile as sf
import torch
from gigaam.onnx_utils import OnnxGigaAMStreaming, load_onnx

from compare_asr import words, distance
from replay_lecture import read_lecture


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("model", "fleurs", "lecture", "report"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    if args.report.exists():
        parser.error("Select a fresh report path.")
    torch.set_num_threads(4)
    start = time.perf_counter()
    sessions, cfg = load_onnx(args.model, provider="CPUExecutionProvider", num_threads=4)
    # Only the punctuated head is used. Both candidates share the same encoder context.
    del cfg.heads["raw"], cfg.decodings["raw"], sessions["heads"]["raw"]
    stream = OnnxGigaAMStreaming(cfg, sessions, future_context_ms=640, word_timestamps=True)
    setup = time.perf_counter() - start

    def run(samples, ref):
        stream.reset_state()
        pieces = []
        packets = []
        cpu = time.process_time()
        started = time.perf_counter()
        first = None
        for offset in range(0, len(samples), 10240):
            audio = torch.from_numpy(np.array(samples[offset:offset + 10240], dtype=np.float32))
            tick = time.perf_counter()
            result = stream.transcribe_partial(audio)["e2e"]
            elapsed = time.perf_counter() - tick
            packets.append(elapsed)
            if result.text and first is None:
                first = (offset + audio.numel()) / 16000 + elapsed
            pieces.append(result.text)
        pieces.append(stream.flush()["e2e"].text)
        text = "".join(pieces).strip()
        return dict(text=text, words=len(words(ref)), edits=distance(words(ref), words(text)),
                    seconds=len(samples)/16000, wall=time.perf_counter()-started,
                    cpu=time.process_time()-cpu, p95_packet=float(np.percentile(packets,95)),
                    first_partial=first)

    with torch.inference_mode():
        manifest = json.loads((args.fleurs/"manifest.json").read_text(encoding="utf8"))
        rows = []
        for row in manifest["samples"]:
            samples, sr = sf.read(args.fleurs/row["file"], dtype="float32")
            assert sr == 16000
            rows.append(dict(file=row["file"], **run(samples, row["ru"])))
        lecture, ref = read_lecture(args.lecture, "savvateev")
        full = run(lecture, ref)
    report = dict(model=args.model.name, context_ms=640, threads=4, setup_seconds=setup,
                  fleurs=rows, fleurs_wer=sum(x["edits"] for x in rows)/sum(x["words"] for x in rows),
                  lecture=full, lecture_wer=full["edits"]/full["words"])
    args.report.parent.mkdir(parents=True, exist_ok=True)
    with args.report.open("x", encoding="utf8") as out:
        json.dump(report, out, ensure_ascii=False, indent=2)
    print(report["model"], report["fleurs_wer"],report["lecture_wer"],flush=True)


if __name__ == "__main__":
    main()
