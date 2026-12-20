"""Data and metric integrity for the independent offline computing probes."""
from pathlib import Path

import pytest


@pytest.fixture
def bench(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "benchmarks"))
    import evaluate_computing
    return evaluate_computing


def test_source_sentences_and_topics_are_disjoint(bench):
    sources, topics, all_ids = set(), set(), set()
    for name, size in zip(bench.SPLITS, (144, 80, 100), strict=True):
        rows = bench.cases(bench.CORPUS / f"{name}.tsv")
        assert len(rows) >= size
        split_topics = {row.id.rsplit("-", 1)[0] for row in rows}
        assert not topics & split_topics
        topics.update(split_topics)
        scores = bench.Scores()
        for row in rows:
            source = " ".join(row.ru.casefold().replace("ё", "е").split())
            assert source not in sources and row.id not in all_ids
            sources.add(source)
            all_ids.add(row.id)
            scores.add(row, row.zh)
        report = scores.report()
        assert report["chrf"] == 100
        assert report["term_recall"]["rate"] == report["identifier"]["rate"] == 1
        assert report["ordinary_false_alarm"]["hits"] == 0
        assert report["ordinary_false_alarm"]["total"] >= 10
        assert report["continuation_terms"]["total"] >= 10


def test_probes_flag_corruption_without_treating_substrings_as_identifiers(bench):
    case = bench.Case("test", True, "SQL, price >= 100", "SQL 查询 price >= 100",
                      (("SQL",), ("查询", "检索")), ("neg",), ("主键", "外键"))
    scores = bench.Scores()
    detail = scores.add(case, "MySQL 检索 Price < 200，主键和外键")
    assert detail["missing"] == ["SQL"]
    assert detail["lost_names"] == ["SQL", "price"]
    assert detail["review"] == ["neg", "digits", "operator"]
    report = scores.report()
    assert report["probe_precision"]["rate"] == report["term_recall"]["rate"] == .5
    assert report["ordinary_false_alarm"]["hits"] == 1
    assert bench.contains("应该使用 COUNT（*）", "COUNT(*)")
    assert not bench.contains("counter", "count")
    assert bench.units("8GB，12ms，100 Mbps") == bench.units("8 GB，12 毫秒，100 Mbit/s")
    assert not bench.units("8GB") == bench.units("8MB")
    assert bench.counts("3.10 3.11", bench.NUMBER) != bench.counts("3.10", bench.NUMBER)


def test_evaluation_rejects_malformed_continuation_or_reference(bench, tmp_path):
    path = tmp_path / "broken.tsv"
    for cue in ("one-1\tyes\tда\t对\t对\t-\t-", "one-1\tno\tда\t对\t错\t-\t-"):
        path.write_text("id\tcontinue\tru\tzh\tterms\trelations\tavoid\n" + cue, encoding="utf8")
        with pytest.raises(ValueError, match="Invalid annotation"):
            bench.cases(path)


def test_audio_probe_requires_spoken_anchor_and_safe_names(bench, tmp_path):
    from evaluate_speech import has_phrase, manifest

    rows = list(manifest(bench.CORPUS / "speech.tsv"))
    assert len(rows) >= 52
    assert {kind for _, kind, _ in rows} >= {"term", "initials", "name", "number"}
    assert has_phrase("ВНЕШНЕГО — ключа", "внешнего ключа")
    assert not has_phrase("ключами", "ключ")
    path = tmp_path / "bad.tsv"
    path.write_text("id\tkind\tru\tzh\tspoken\tterms\n../1\tterm\tда\t对\tда\t对\n", encoding="utf8")
    with pytest.raises(ValueError, match="Invalid speech annotation"):
        list(manifest(path))


def test_model_never_receives_test_labels_or_context_from_previous_task(bench):
    from types import SimpleNamespace
    from live_subtitles.pipeline.unified import UnifiedPipeline

    seen = []

    class Model:
        actual_device = "cpu"
        last_metrics = SimpleNamespace(translation_seconds=0.)

        def translate(self, source, *, previous="", **kw):
            seen.append((source, previous))
            return "答案"

    model = UnifiedPipeline()
    model.translator = Model()
    cases = [bench.Case(f"a-{i}", i == 1, ru, "参考", (("参考",),), (), ())
             for i, ru in enumerate(["Объявите класс.", "Зачем?", "Почему?"])]
    for context in ("production", "last", "two", "none"):
        seen.clear()
        data = bench.evaluate(model, cases, context)
        assert data["scores"]["term_recall"]["hits"] == 0
        assert [t[0] for t in seen] == [row.ru for row in cases]
        assert not seen[0][1] and not seen[-1][1]
        assert seen[1][1] in ("", cases[0].ru)
        if context == "none":
            assert not seen[1][1]


def test_paired_review_is_bound_to_exact_inputs_and_outputs(bench):
    import json
    from compare_computing import compare, fingerprint, review_counts

    rows = [{"id": "a", "zh": "数据库"}, {"id": "b", "zh": "省略"}]
    reviewed = {"source_sha256": "1234", "output_sha256": {"new": fingerprint(rows)},
                "both": {"decision": {"b": "changed operation"}}, "new": {"object": {"b": "bad object"}}}
    details = review_counts(reviewed, "new", rows, "1234")
    assert details["reviewed"] == 2 and details["severe"] == 1
    with pytest.raises(ValueError, match="not for these"):
        review_counts(reviewed, "new", rows[::-1], "1234")
    with pytest.raises(ValueError, match="not for these"):
        review_counts(reviewed, "new", rows, "changed")
    with pytest.raises(ValueError, match="same model"):
        compare(dict(model="a", device="gpu"), dict(model="a", device="cpu"), ["dev"])
    frozen = json.loads((bench.CORPUS / "review-130.json").read_text(encoding="utf8"))
    ids = {item.id for item in bench.cases(bench.CORPUS / "holdout.tsv")}
    for group in ["both", *frozen["output_sha256"]]:
        for labels in frozen[group].values():
            assert set(labels) <= ids


def test_speech_replay_counts_missing_words_without_normalizing_raw_wer(bench):
    from itertools import product
    from compare_asr import aligned_errors, distance
    from replay_computing import score

    for expected, actual in product(([], ["а"], ["а", "два"], ["б", "а", "2"]), repeat=2):
        errors = aligned_errors(expected, actual)
        assert errors["edits"] == distance(expected, actual)
        assert errors["edits"] == errors["deletions"] + errors["substitutions"] + errors["insertions"]
    case = bench.Case("count", False, "два узла", "两个节点", (("两", "2"), ("节点",)), (), ())
    result = score([(case, "number", "два")], ["2 узла"], ["两个节点"])
    assert result["asr"]["wer"] == .5 and result["asr_anchors"]["number"]["hits"] == 1
    empty = score([(case, "number", "два")], [""], [""])
    assert empty["asr"]["deletions"] == 2 and empty["missing_translations"] == 1
    assert empty["translation"]["term_recall"]["hits"] == 0


def test_speech_replay_verifies_boundaries_and_does_not_truncate_existing_audio(bench, tmp_path):
    from types import SimpleNamespace
    import numpy as np
    import soundfile as sf
    from replay_computing import assemble, group_cues, RATE

    items = [(SimpleNamespace(id=name), "term", "") for name in ("a", "b")]
    for item, _, _ in items:
        sf.write(tmp_path / (item.id + ".wav"), np.zeros(RATE // 2, dtype="float32"), RATE)
    out = tmp_path / "joined.wav"
    edges, seconds = assemble(items, tmp_path, out)
    assert seconds == 3 and edges == [0, RATE, RATE * 3]
    with pytest.raises(FileExistsError):
        assemble(items, tmp_path, out)
    assert sf.info(out).frames == seconds * RATE
    cues = [("00:00:00,010 --> 00:00:00,200", ("два", "两")),
            ("00:00:00,201 --> 00:00:00,500", ("узла", "个节点"))]
    assert group_cues(cues, edges, 1) == ["两个节点", ""]
    assert group_cues(cues, edges, 0) == ["два узла", ""]
    with pytest.raises(ValueError, match="boundary"):
        group_cues([("00:00:00,990 --> 00:00:01,400", ("а", "好"))], edges, 0)


def test_release_rechecks_audio_bytes_and_shape_before_scoring(bench, tmp_path):
    import hashlib
    import numpy as np
    import soundfile as sf
    from evaluate_release import read_sample

    path = tmp_path / "123.wav"
    sf.write(path, np.zeros(16000, dtype="float32"), 16000)
    row = {"id": "probe", "file": path.name, "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
    assert len(read_sample(tmp_path, row)) == 16000
    with pytest.raises(ValueError, match="local FLEURS"):
        read_sample(tmp_path, dict(row, file="../123.wav"))
    with pytest.raises(ValueError, match="recording changed"):
        read_sample(tmp_path, dict(row, sha256="0" * 64))
    for name, rate, shape in (("fast", 44100, 16000), ("two", 16000, (16000, 2)), ("empty", 16000, 0)):
        sample = tmp_path / f"{name}.wav"
        sf.write(sample, np.zeros(shape, dtype="float32"), rate)
        with pytest.raises(ValueError, match="16 kHz mono"):
            read_sample(tmp_path, dict(row, file=sample.name, sha256=hashlib.sha256(sample.read_bytes()).hexdigest()))
