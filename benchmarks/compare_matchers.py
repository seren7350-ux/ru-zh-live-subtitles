"""Small development-only timing and selectivity experiment, in fresh processes.

Use a scratch environment with psutil, pymorphy3 and pyahocorasick. No external
dictionary or automaton is packaged. Only test strings from dev and tune are read.
"""
from __future__ import annotations

import argparse
import csv
from functools import lru_cache
from importlib.metadata import distribution
import json
from pathlib import Path
import re
import subprocess
import sys
import time

import psutil

ROOT = Path(__file__).resolve().parents[1]
KINDS = ("literal", "lemma", "lemma_cached", "aho", "trie", "shipping")
PRIMARY = ("первичный ключ", "первичного ключа", "первичному ключу",
           "первичным ключом", "первичные ключи", "первичных ключей")
BAD = ("первичную ключ", "первичный ключа", "первичным ключей", "первичных ключом",
       "первичный ключик", "первичный. Ключ", "первичный ключевой", "первичный_ключ")


def sentences():
    for name in ("dev", "tune"):
        with (ROOT / f"benchmarks/computing/{name}.tsv").open(encoding="utf8") as f:
            for row in csv.DictReader(f, delimiter="\t", quoting=csv.QUOTE_NONE):
                yield row["ru"]


def normal(s):
    return re.findall(r"\w+", s.casefold().replace("ё", "е"))


def build(kind):
    from live_subtitles.translation.inflection import inflections

    data = json.loads((ROOT / "resources/terminology.json").read_text(encoding="utf8"))
    if kind == "shipping":
        from live_subtitles.translation.terminology import Terminology

        vocab = Terminology(data)
        return lambda s: {zh for _, zh in vocab.plan(s).hints}
    phrases = {}
    for rows in data["subjects"].values():
        for row in rows:
            if "spoken" in row:
                continue
            for text in [row["ru"], *row.get("aliases", [])]:
                phrases[text] = row["zh"]
            if kind in ("aho", "trie") and "head" in row:
                for form, counted in inflections(row["ru"], row["head"]):
                    if not counted:
                        phrases[form] = row["zh"]
    if kind == "aho":
        import ahocorasick
        machine = ahocorasick.Automaton()
        for phrase, zh in phrases.items():
            machine.add_word(" " + " ".join(normal(phrase)) + " ", zh)
        machine.make_automaton()
        return lambda s: {v for _, v in machine.iter(" " + " ".join(normal(s)) + " ")}

    tokenize = normal
    if kind.startswith("lemma"):
        import pymorphy3
        morph = pymorphy3.MorphAnalyzer()

        def first(word):
            return morph.parse(word)[0].normal_form

        parse = lru_cache(maxsize=4096)(first) if kind == "lemma_cached" else first

        def tokenize(s):
            return [parse(token) for token in normal(s)]

    trie = {}
    for phrase, target in phrases.items():
        node = trie
        for token in tokenize(phrase):
            node = node.setdefault(token, {})
        node[""] = target

    def search(s):
        found = set()
        tokens = tokenize(s)
        for i in range(len(tokens)):
            current = trie
            for j in range(i, len(tokens)):
                current = current.get(tokens[j])
                if not current:
                    break
                if "" in current:
                    found.add(current[""])
        return found
    return search


def disk(name):
    package = distribution(name)
    return {"version": package.version, "installed_bytes": sum(
        entry.size or 0 for entry in package.files or () if entry.suffix != ".pyc")}


def trial(kind):
    samples = list(sentences())
    process = psutil.Process()
    before = process.memory_info().rss
    start = time.perf_counter()
    match = build(kind)
    initialized = time.perf_counter()
    times = []
    for _ in range(6):
        lap = []
        for sentence in samples:
            a = time.perf_counter_ns()
            match(sentence)
            lap.append((time.perf_counter_ns() - a) / 1e6)
        times.append(lap)
    after = process.memory_info().rss

    def p95(ms):
        return round(sorted(ms)[(95 * len(ms) - 1) // 100], 5)

    return {"setup_ms": round(1000 * (initialized - start), 2),
            "rss_delta": after - before, "first_pass_p95_ms": p95(times[0]),
            "warm_p95_ms": p95(sum(times[1:], [])),
            "primary_forms": sum("主键" in match(s) for s in PRIMARY),
            "invalid_pairs": sum("主键" in match(s) for s in BAD)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--one", choices=KINDS)
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    if args.one:
        print(json.dumps(trial(args.one)))
        return
    results = {"dependencies": {name: disk(name) for name in (
        "pymorphy3", "pymorphy3-dicts-ru", "pyahocorasick")}}
    for kind in KINDS:
        results[kind] = json.loads(subprocess.check_output(
            [sys.executable, __file__, "--one", kind], text=True))
    if args.report:
        with args.report.open("x", encoding="utf8") as stream:
            json.dump(results, stream, indent=2)
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
