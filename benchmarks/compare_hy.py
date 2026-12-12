"""Score GGUF translation on identical inputs with the installed backend."""
import argparse
import ctypes
from ctypes import wintypes
import json
import re
import statistics
import time
from pathlib import Path

from sacrebleu import corpus_chrf

from terminology import terminology_hits
from live_subtitles.translation.hy_mt import HyTranslator


def cpu_seconds(process):
    fields = [ctypes.c_ulonglong() for _ in range(4)]
    if not ctypes.windll.kernel32.GetProcessTimes(wintypes.HANDLE(process._handle), *(ctypes.byref(v) for v in fields)):
        raise ctypes.WinError()
    return (fields[2].value + fields[3].value) / 10_000_000


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("executable", "model", "fleurs", "report"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    if args.report.exists():
        parser.error("Select a fresh report path.")
    bench = Path(__file__).parent
    translator = HyTranslator(args.executable, args.model)
    terms = json.loads((bench / "mathematics_glossary.json").read_text(encoding="utf8"))
    corpora = {n:json.loads((bench/n).read_text(encoding="utf8")) for n in (
        "classroom_translation_holdout.json","translation_samples.json")}
    manifest=json.loads((args.fleurs/"manifest.json").read_text(encoding="utf8"))
    corpora["fleurs"] = [dict(source=s["ru"],reference=s["zh"]) for s in manifest["samples"]]
    report = dict(model=args.model.name,threads=translator.threads,corpora={})
    try:
        start=time.perf_counter()
        translator.prepare()
        report["device"] = translator.actual_device
        if translator.actual_device != "cpu":
            report["threads"] = 1
        report["setup_seconds"]=time.perf_counter()-start
        for name, samples in corpora.items():
            rows=[]
            for sample in samples:
                source=sample["source"]
                matched={k:v for k,v in terms.items() if re.search(r"(?<!\w)"+re.escape(k)+r"(?!\w)",source,re.I)}
                start=time.perf_counter()
                cpu=cpu_seconds(translator.server.child)
                output=translator.translate(source,terms=matched)
                elapsed=time.perf_counter()-start
                hits,total,_=terminology_hits(output,sample.get("required_terms",[]))
                rows.append(dict(source=source,reference=sample["reference"],translation=output,
                                 seconds=elapsed,cpu_seconds=cpu_seconds(translator.server.child)-cpu,hits=hits,total=total))
            report["corpora"][name]=dict(rows=rows,median_seconds=statistics.median(r["seconds"] for r in rows),
                hits=sum(r["hits"] for r in rows),total=sum(r["total"] for r in rows),
                chrf=corpus_chrf([r["translation"] for r in rows],[[r["reference"] for r in rows]]).score)
            print(name,report["corpora"][name]["chrf"],flush=True)
    finally:
        translator.close()
    args.report.parent.mkdir(parents=True,exist_ok=True)
    with args.report.open("x",encoding="utf8") as out:
        json.dump(report,out,ensure_ascii=False,indent=2)


if __name__ == "__main__":
    main()
