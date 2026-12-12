"""Paired wall-clock 64-second lecture replays using the release workers for each quantization."""
import argparse
import json
from pathlib import Path
import time

from compare_hy import cpu_seconds
from soak_audio import working_set_mib
from replay_lecture import read_lecture, replay
from live_subtitles.asr.native_cpu import NativeCpuRecognizer
from live_subtitles.pipeline.base import PipelinePrepareMetrics
from live_subtitles.pipeline.unified import UnifiedPipeline
from live_subtitles.realtime.upstream_segments import UpstreamSegmenter
from live_subtitles.translation.hy_mt import HyTranslator


class TrialPipeline(UnifiedPipeline):
    def __init__(self, assets, asr, mt):
        self.directory = assets
        self.recognizer = NativeCpuRecognizer(asr, features=assets/"asr/features.npz")
        self.translator = HyTranslator(assets/"llama/llama-server.exe", mt, glossary=assets/"terminology.json")
        self.prepare_metrics = None

    def prepare(self, on_progress=None):
        if self.prepare_metrics is None:
            start = time.perf_counter()
            self.recognizer.prepare()
            mid = time.perf_counter()
            self.translator.prepare()
            end = time.perf_counter()
            self.prepare_metrics = PipelinePrepareMetrics(mid-start, end-mid, end-start)
        return self.prepare_metrics


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("parquet", "assets", "asr", "ggufs", "srt_dir", "report"):
        parser.add_argument(key, type=Path)
    parser.add_argument("--valley-window-blocks", type=int, default=UpstreamSegmenter.valley_window_blocks)
    args = parser.parse_args()
    if args.valley_window_blocks < 4 or args.report.exists():
        parser.error("Use at least four search blocks and a new report file.")
    UpstreamSegmenter.valley_window_blocks = args.valley_window_blocks
    source, _ = read_lecture(args.parquet, "savvateev")
    samples = source[:64*16000].copy()
    del source
    reports = []
    for precision, quant in [("int4","Q8_0"),("fp32","Q4_K_M"),("int8","Q8_0"),("fp32","Q8_0")]:
        directory = args.srt_dir/f"{precision}-{quant}"
        directory.mkdir(exist_ok=False, parents=True)
        pipeline = TrialPipeline(args.assets,args.asr/precision,args.ggufs/f"Hy-MT3-1.8B-{quant}.gguf")
        try:
            cpu = time.process_time()
            started = time.perf_counter()
            result = replay(samples,pipeline,directory)
            result.update(asr=precision,mt=quant,valley_window_blocks=args.valley_window_blocks,
                          cpu_python=time.process_time()-cpu,
                          elapsed=time.perf_counter()-started, cpu_mt=cpu_seconds(pipeline.translator.server.child),
                          peak_mt_mib=working_set_mib(int(pipeline.translator.server.child._handle), peak=True))
            reports.append(result)
            print(precision,quant,result["complete"],result["subtitles"]["p95_chinese_latency_seconds"],flush=True)
        finally:
            pipeline.close()
    with args.report.open("x", encoding="utf8") as stream:
        json.dump(reports,stream,ensure_ascii=False,indent=2)
    if not all(r["complete"] for r in reports):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
