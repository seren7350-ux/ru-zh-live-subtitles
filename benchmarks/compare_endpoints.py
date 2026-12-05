"""Measure native streaming with live endpointing on the same lecture and FLEURS corpus."""
import argparse
import json
import time
from pathlib import Path

import numpy as np
import soundfile as sf

from reference_stream import GigaAMStream
from progressive_segments import StreamingSegmenter
from live_subtitles.realtime.native_segments import NativeSegmenter
from live_subtitles.realtime.vad_model import SileroOnnxVad
from compare_asr import distance, words
from replay_lecture import read_lecture, blocks
from soak_audio import working_set_mib


def run(recognizer, vad, samples, reference, splitter=StreamingSegmenter):
    vad.reset()
    processor = splitter(recognizer)
    segments = []
    cpu = time.process_time()
    wall = time.perf_counter()
    for offset, block, count in blocks(samples):
        for item in processor.process(block,vad.speech_probability(block),offset/16000,valid_samples=count):
            segments.append(item)
    segments.extend(processor.flush())
    elapsed = time.perf_counter()-wall
    total_cpu = time.process_time()-cpu
    text = " ".join(s.russian_text for s in segments)
    ref = words(reference)
    return dict(words=len(ref),edits=distance(ref,words(text)),wall=elapsed,cpu=total_cpu,
                audio_seconds=len(samples)/16000, empty=processor.empty_transcripts,
                short=processor.ignored_short_segments,
                rows=[dict(start=s.start_sample/16000,end=s.end_sample/16000,text=s.russian_text,
                           forced=s.forced_split,asr_seconds=s.asr_seconds) for s in segments])


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ("model","fleurs","lecture","report"):
        parser.add_argument(name,type=Path)
    parser.add_argument("--native-iterator", action="store_true")
    parser.add_argument("--name", default="savvateev")
    args=parser.parse_args()
    if args.report.exists():
        parser.error("Choose a new report path.")
    recognizer=GigaAMStream(args.model)
    recognizer.prepare()
    vad=SileroOnnxVad()
    vad.prepare()
    splitter = NativeSegmenter if args.native_iterator else StreamingSegmenter
    rows=[]
    for source in json.loads((args.fleurs/"manifest.json").read_text(encoding="utf8"))["samples"]:
        audio,sr=sf.read(args.fleurs/source["file"],dtype="float32")
        assert sr==16000
        rows.append(dict(file=source["file"],**run(recognizer,vad,audio,source["ru"],splitter)))
    audio,ref=read_lecture(args.lecture,args.name)
    lecture=run(recognizer,vad,audio,ref,splitter)
    report=dict(model=args.model.name,context_ms=640,threads=4,spinning=False,fleurs=rows,
                endpoint=splitter.__name__, recording=args.name,
                fleurs_wer=sum(x["edits"] for x in rows)/sum(x["words"] for x in rows),
                lecture=lecture,lecture_wer=lecture["edits"]/lecture["words"],end_rss_mib=working_set_mib())
    with args.report.open("x",encoding="utf8") as out:
        json.dump(report,out,indent=2,ensure_ascii=False)
    print(args.model.name,report["fleurs_wer"],report["lecture_wer"],flush=True)


if __name__=="__main__":
    main()
