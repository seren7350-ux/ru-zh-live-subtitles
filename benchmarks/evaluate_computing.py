"""Offline RU→ZH computing evaluation. Select the implementation with PYTHONPATH.

Do not put either the development reference or the expected terms in a prompt.
The detailed local JSON contains model output. Only publish audited aggregates.
"""
from __future__ import annotations

import argparse
from collections import Counter
import csv
from dataclasses import dataclass, field
import hashlib
import json
import math
from pathlib import Path
import re
import time
import unicodedata

from sacrebleu.metrics import CHRF

CORPUS = Path(__file__).with_name("computing")
SPLITS = ("dev", "tune", "holdout")
# These are review flags, NOT a semantic correctness oracle. In particular a
# missing literal negation can be correct ("не удаляя" → "保留").
RELATIONS = {
    "neg": r"不|无|没|禁止|别|避免|勿|未|切忌|莫|保留",
    "must": r"必须|需|应|得|务必|要",
    "only": r"只|仅|才|方可|唯",
    "if": r"如|若|当|只要|一旦|假设|假如|则|的话|时|条件",
    "iff": r"当且仅当|充要|等价",
    "least": r"至少|不少于|不得少于|不低于|最低|最少|≥|>=",
    "most": r"至多|不超过|不得超过|不能超过|最多|不大于|上限|≤|<=",
    "more": r"大于|超过|多于|高于|>",
    "less": r"小于|低于|少于|不足|<",
    "except": r"除|以外|之外|例外",
    "cause": r"因为|由于|因此|所以|因而|导致|使得|从而|原因|以致",
    "order": r"先.*(后|再|接着)|之后|以前|之前|以后|然后|接下来",
}
LATIN = re.compile(r"[A-Za-z][A-Za-z0-9_]*(?:[./:-][A-Za-z0-9_]+)*")
NUMBER = re.compile(r"\d+(?:[.,]\d+)*")
UNITS = re.compile(r"(?<=\d)\s*(毫秒|ms|秒|GB|MB|KB|GB/s|MHz|GHz|Mbit/s|%|元|卢布|字节)(?![A-Za-z/])")
SYMBOLS = re.compile(r">=|<=|!=|<>|[<>=]")


def normal(text: str) -> str:
    return unicodedata.normalize("NFKC", text).translate(str.maketrans(
        {"–": "-", "‑": "-", "−": "-", "≥": ">=", "≤": "<=", "≠": "!="}))


def contains(text: str, term: str) -> bool:
    """Allow spacing differences inside Chinese. Keep identifier boundaries and case."""
    term = normal(term)
    if not re.search(r"[a-zA-Z0-9]", term):
        return "".join(term.split()) in "".join(normal(text).split())
    pattern = r"\s*".join(re.escape(token) for token in term.split())
    if term[0].isascii() and term[0].isalnum():
        pattern = r"(?<![a-zA-Z0-9_])" + pattern
    if term[-1].isascii() and term[-1].isalnum():
        pattern += r"(?![a-zA-Z0-9_])"
    return re.search(pattern, normal(text)) is not None


def parts(value: str, sep: str) -> tuple[str, ...]:
    if value == "-":
        return ()
    items = tuple(value.split(sep))
    if not all(items):
        raise ValueError(f"Empty annotation in {value!r}")
    return items


@dataclass(frozen=True)
class Case:
    id: str
    follows: bool
    ru: str
    zh: str
    terms: tuple[tuple[str, ...], ...]
    relations: tuple[str, ...]
    avoid: tuple[str, ...]

    @property
    def identifiers(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys(word for word in LATIN.findall(self.ru) if contains(self.zh, word)))


def cases(path: Path) -> list[Case]:
    data = []
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.reader(stream, delimiter="\t", quoting=csv.QUOTE_NONE)
        if next(reader) != "id continue ru zh terms relations avoid".split():
            raise ValueError("Unexpected corpus schema")
        for key, follow, ru, zh, terms, relations, avoid in reader:
            item = Case(key, follow == "yes", ru, zh,
                        tuple(parts(group, "|") for group in parts(terms, ";")),
                        parts(relations, ","), parts(avoid, "|"))
            if (not ru.strip() or not zh.strip() or follow not in ("yes", "no")
                    or item.follows and (not data or data[-1].id.rsplit("-", 1)[0] != key.rsplit("-", 1)[0])
                    or set(item.relations) - RELATIONS.keys()
                    or any(not any(contains(zh, term) for term in group) for group in item.terms)
                    or any(contains(zh, term) for term in item.avoid)):
                raise ValueError(f"Invalid annotation: {key}")
            data.append(item)
    if not data or len({item.id for item in data}) != len(data):
        raise ValueError("Missing or duplicate cases")
    return data


def counts(text: str, pattern: re.Pattern) -> Counter:
    return Counter(x.replace(",", ".") for x in pattern.findall(normal(text)))


def units(text: str) -> Counter:
    return Counter(UNITS.findall(normal(text).replace("Mbps", "Mbit/s")
                                 .replace("兆比特每秒", "Mbit/s").replace("ms", "毫秒")
                                 .replace("吉字节", "GB").replace("兆字节", "MB")))


def ratio(hits: int, total: int) -> dict:
    return {"hits": hits, "total": total, "rate": round(hits / total, 5) if total else None}


def distribution(values: list[float]) -> dict:
    ordered = sorted(values)
    return {label: round(ordered[math.ceil(p * len(ordered)) - 1], 4)
            for label, p in (("p50", .5), ("p95", .95), ("max", 1.))} if ordered else {}


@dataclass
class Scores:
    reference: list[str] = field(default_factory=list)
    hypothesis: list[str] = field(default_factory=list)
    total: Counter = field(default_factory=Counter)
    hits: Counter = field(default_factory=Counter)

    def _check(self, key: str, ok: bool) -> None:
        self.total[key] += 1
        self.hits[key] += int(ok)

    def add(self, case: Case, text: str) -> dict:
        self.reference.append(case.zh)
        self.hypothesis.append(text)
        missing = []
        for group in case.terms:
            ok = any(contains(text, alternative) for alternative in group)
            self._check("term_recall", ok)
            if case.follows:
                self._check("continuation_terms", ok)
            if not ok:
                missing.append(group[0])
        if case.terms:
            self._check("all_terms_per_cue", not missing)
        extras = [term for term in case.avoid if contains(text, term)]
        if case.avoid:
            self._check("ordinary_false_alarm", bool(extras))
        lost = []
        for name in case.identifiers:
            ok = contains(text, name)
            self._check("identifier", ok)
            if not ok:
                lost.append(name)
        flags = []
        for rel in case.relations:
            ok = re.search(RELATIONS[rel], normal(text)) is not None
            self._check("relation_marker", ok)
            if not ok:
                flags.append(rel)
        for key, get in (("digits", lambda s: counts(s, NUMBER)), ("units", units),
                         ("operator", lambda s: counts(s, SYMBOLS))):
            ref = get(case.zh)
            actual = get(text)
            if ref:
                self._check(key, ref == actual)
            if actual != ref:
                flags.append(key)
        return {"missing": missing, "unexpected": extras, "lost_names": lost, "review": flags}

    def report(self) -> dict:
        correct = self.hits["term_recall"]
        return {
            "n": len(self.reference),
            "chrf": round(CHRF().corpus_score(self.hypothesis, [self.reference]).score, 4),
            **{k: ratio(self.hits[k], n) for k, n in sorted(self.total.items())},
            # A negative probe has one forbidden concept, sometimes several synonyms.
            "probe_precision": ratio(correct, correct + self.hits["ordinary_false_alarm"]),
        }


def evaluate(pipeline, items: list[Case], context: str = "production", sources=None) -> dict:
    from live_subtitles.realtime.confirmed_speech import ConfirmedSpeech
    from live_subtitles.realtime.segment_processor import QueuedSegment, SegmentProcessor

    overall, continued = Scores(), Scores()
    details, history = [], []
    processor = None
    model = pipeline.translator
    backend = model.actual_device
    for i, item in enumerate(items, 1):
        if processor is None or not item.follows:
            processor = SegmentProcessor(pipeline, smart_segments=True, retain_results=False)
            history.clear()
        source = item.ru if sources is None else sources[item.id]
        start = time.perf_counter()
        text = ""
        if not source:
            processor = None
        elif context == "evidence":
            plan = model.terminology.plan(source, previous=" ".join(history[-1:]))
            text = model.translate(plan.source, terms=dict(plan.hints))
        elif context == "production":
            # Use exactly the neighboring confirmed-source selection and prompt
            # used during live speech. No transcription or segmentation is being timed.
            voice = ConfirmedSpeech(0, 16000, i * 2., i * 2. + 1., False, source, 0.)
            result = processor._process(QueuedSegment(i, voice, start, start))
            if not result.succeeded:
                raise RuntimeError(f"{item.id}: {result.error}")
            text = result.chinese_text
        else:
            previous = {"none": "", "last": " ".join(history[-1:]),
                        "two": " ".join(history[-2:]), "structured": " ".join(history[-1:])}[context]
            text = model.translate(source, previous=previous)
        elapsed = (time.perf_counter() - start) * 1000.
        if model.actual_device != backend:
            raise RuntimeError("Backend changed during evaluation")
        history.append(source)
        if item.follows:
            continued.add(item, text)
        detail = {"id": item.id, "zh": text, "ms": round(elapsed, 4), **overall.add(item, text)}
        if source and context != "evidence" and hasattr(model, "last_terms_ms"):
            detail["term_ms"] = round(model.last_terms_ms, 5)
        details.append(detail)

    return {"scores": overall.report(), "continuations": continued.report() if continued.reference else None,
            "ms": distribution([d["ms"] for d in details]),
            "term_ms": distribution([d["term_ms"] for d in details if "term_ms" in d]),
            "rows": details}


def pipeline_for(assets: Path, glossary: Path | None, device: str, *, context: str = "production"):
    from live_subtitles.pipeline.unified import UnifiedPipeline
    from live_subtitles.translation.hy_mt import HyTranslator

    class PlainPrompt(HyTranslator):
        def uses_background(self, source, previous):
            return False

    class BackgroundPrompt(HyTranslator):
        def _prompt(self, source, previous, terms):
            if not previous:
                return super()._prompt(source, previous, terms)
            hints = "\n".join(f"{k} 翻译成 {v}" for k, v in terms.items())
            return (f"【背景信息】\n{previous[-320:]}\n{hints}\n\n"
                    f"请结合背景信息将以下文本翻译为中文。\n\n【待翻译文本】\n{source}")

    pipeline = UnifiedPipeline(assets)
    cls = {"structured": BackgroundPrompt, "last": PlainPrompt, "two": PlainPrompt}.get(context, HyTranslator)
    pipeline.translator = cls(
        assets / "llama" / "llama-server.exe", assets / "mt" / "Hy-MT3-1.8B-Q8_0.gguf",
        mode=device, glossary=glossary or assets / "terminology.json")
    return pipeline


def main():
    import live_subtitles
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("assets", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--glossary", type=Path)
    parser.add_argument("--split", choices=SPLITS, nargs="+", default=["dev"])
    parser.add_argument("--context", choices=["production", "none", "last", "two", "structured", "evidence"], default="production")
    parser.add_argument("--variant", choices=["literal", "inflected", "full"], default="full",
                        help="Ablate the curated resource, preserving the selected runtime.")
    parser.add_argument("--device", choices=["auto", "cpu"], default="auto")
    parser.add_argument("--require-gpu", action="store_true")
    args = parser.parse_args()
    pipeline = pipeline_for(args.assets, args.glossary, args.device, context=args.context)
    try:
        model = pipeline.translator
        if args.variant != "full":
            from live_subtitles.translation.terminology import Terminology, read
            entries = read(args.glossary or args.assets / "terminology.json")
            for topic, records in entries["subjects"].items():
                entries["subjects"][topic] = [record for record in records if "spoken" not in record]
                if args.variant == "literal":
                    for record in records:
                        record.pop("head", None)
            model.terminology = Terminology(entries)
        load = model.prepare()
        if (args.require_gpu and model.actual_device == "cpu"
                or args.device == "cpu" and model.actual_device != "cpu"):
            raise RuntimeError(f"Unexpected device {model.actual_device}. Check RU_ZH_TRANSLATION_DEVICE.")
        result = {"version": getattr(live_subtitles, "__version__", None),
                  "model": model.model_name, "device": model.actual_device, "load_seconds": load,
                  "context": args.context, "variant": args.variant, "splits": {}}
        for split in args.split:
            path = CORPUS / (split + ".tsv")
            data = evaluate(pipeline, cases(path), args.context)
            data["sha256"] = hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
            result["splits"][split] = data
            if split != "holdout":
                print(split, data["scores"], data["ms"], flush=True)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with args.output.open("x", encoding="utf-8") as stream:
            json.dump(result, stream, ensure_ascii=False, indent=2)
    finally:
        pipeline.close()


if __name__ == "__main__":
    main()
