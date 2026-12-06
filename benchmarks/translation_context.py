"""Paired context ablation on consecutive, publicly recorded lecture fragments."""
import argparse
import json
from pathlib import Path
import time
from functools import lru_cache

from sacrebleu import corpus_chrf
from live_subtitles.translation.hy_mt import HyTranslator

# Chinese references authored for this development comparison, before inference.
EXAMPLES = {"savvateev": {
    1: "这些变换都使这个三角形保持不变。",
    2: "不过，实际上从这里还能得出更多结论。",
    6: "我们可以在它原来的位置写一张表。",
    7: "乘法，更准确地说，是复合。",
    8: "这些变换的复合。",
}, "zaliznyak": {
    1: "在这里这并不十分重要，因为最终的复原结果相当可靠，而且",
    2: "接下来可以读出的是收信人。",
    8: "还有“第二个”等等。当时人们不多加考虑，直接按出生顺序给孩子起名，仅此而已。",
    10: "这是从木桶里发起来的面团。我很能想象什么样的人会得到这样的绰号。",
    11: "无论如何，这个名字和绰号在俄罗斯传统中确实存在，相关姓氏也很常见。",
}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("assets", type=Path)
    parser.add_argument("report", type=Path)
    parser.add_argument("--paired", action="store_true",
                        help="Also compare the previous completed source/translation pair from LiveTranslate.")
    args = parser.parse_args()
    translator = HyTranslator(args.assets/"llama/llama-server.exe", args.assets/"mt/Hy-MT3-1.8B-Q8_0.gguf",
                              glossary=args.assets/"terminology.json")
    rows = []
    translate_previous = lru_cache(maxsize=32)(translator.translate)
    try:
        translator.prepare()
        for lecture, references in EXAMPLES.items():
            corpus = Path(__file__).with_name("unified-results")/f"native-int4-{lecture}.json"
            segments = json.loads(corpus.read_text("utf8"))["lecture"]["rows"]
            for index, reference in references.items():
                source = segments[index]["text"]
                previous = segments[index-1]["text"]
                row = dict(lecture=lecture, index=index, source=source, previous=previous, reference=reference)
                contexts = [("single", ""), ("context", previous)]
                if args.paired:
                    # LiveTranslate translator._format_context (MIT, 190ef02).
                    # One complete turn, obtained without using the human reference.
                    contexts.append(("paired", f"Source: {previous}\nTranslation: {translate_previous(previous)}"))
                for key, context in contexts:
                    started = time.perf_counter()
                    row[key] = translator.translate(source, previous=context)
                    row[key+"_seconds"] = time.perf_counter()-started
                rows.append(row)
    finally:
        translator.close()
    scores = {key: corpus_chrf([r[key] for r in rows], [[r["reference"] for r in rows]]).score
              for key in (("single", "context", "paired") if args.paired else ("single", "context"))}
    with args.report.open("x", encoding="utf8") as target:
        json.dump(dict(scores=scores,rows=rows),target,indent=2,ensure_ascii=False)
    print(scores)


if __name__ == "__main__":
    main()
