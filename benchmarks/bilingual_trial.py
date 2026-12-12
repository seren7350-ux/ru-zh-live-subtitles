"""Wall-clock microphone replay with both ASR and local GGUF translation running."""
import argparse
import json
import sys
import threading
import time
from pathlib import Path

from compare_hy import cpu_seconds
from replay_lecture import REVISION, read_lecture, replay
from soak_audio import working_set_mib
from live_subtitles.pipeline.unified import UnifiedPipeline
from live_subtitles.realtime.upstream_segments import UpstreamSegmenter


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("parquet", "assets", "directory", "report"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--lecture", default="zaliznyak")
    parser.add_argument("--seconds", type=int)
    parser.add_argument("--valley-window-blocks", type=int, default=UpstreamSegmenter.valley_window_blocks)
    args = parser.parse_args()
    if args.report.exists():
        parser.error("Report already exists.")
    if args.valley_window_blocks < 4:
        parser.error("The upstream valley search requires at least four blocks.")
    UpstreamSegmenter.valley_window_blocks = args.valley_window_blocks
    args.directory.mkdir(exist_ok=False, parents=True)
    source, _ = read_lecture(args.parquet, args.lecture)
    if args.seconds:
        source = source[:16000 * args.seconds].copy()

    def restrict_socket(event, values):
        if event == "socket.connect" and values[1][0] != "127.0.0.1":
            raise RuntimeError("External connection attempted during offline replay")
        if event == "socket.getaddrinfo" and values[0] != "127.0.0.1":
            raise RuntimeError("External DNS attempted during offline replay")
    sys.addaudithook(restrict_socket)
    pipeline = UnifiedPipeline(args.assets)
    memory = []
    finished = threading.Event()

    def monitor():
        while not finished.wait(2):
            child = pipeline.translator.server.child if pipeline.translator is not None else None
            if child is not None and child.poll() is None:
                memory.append([round(time.perf_counter()-started, 2), working_set_mib(),
                               working_set_mib(int(child._handle))])

    started = time.perf_counter()
    cpu = time.process_time()
    sampling = threading.Thread(target=monitor)
    sampling.start()
    try:
        metrics = replay(source, pipeline, args.directory)
        report = dict(revision=REVISION, lecture=args.lecture, asr="GigaAM-v4 RNNT FP32", gguf=pipeline.translator.model_name,
                      use_context=False, runtime=type(pipeline.recognizer).__name__, audio_seconds=len(source)/16000,
                      valley_window_blocks=args.valley_window_blocks,
                      elapsed=time.perf_counter()-started, cpu_python=time.process_time()-cpu,
                      cpu_translator=cpu_seconds(pipeline.translator.server.child), memory_columns=["s","parent_MiB","MT_MiB"],
                      memory=memory, asr_loads=pipeline.recognizer.model_load_count, mt_loads=pipeline.translator.model_load_count,
                      **metrics)
    finally:
        finished.set()
        sampling.join()
        pipeline.close()
    with args.report.open("x", encoding="utf8") as stream:
        json.dump(report, stream, ensure_ascii=False, indent=2)
    print(args.lecture, report["complete"], report["srt_cues"])
    if not report["complete"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
