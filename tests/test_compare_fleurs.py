"""The paired generalization report must keep all examples and exclude tuning inputs."""
from copy import deepcopy
from pathlib import Path

import pytest


@pytest.fixture
def study(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).parents[1] / "benchmarks"))
    import compare_fleurs as bench

    extra, held = [], []
    for i in range(24, 1200):
        (extra if bench.development(i, i) else held).append(i)
    ids = [*range(24), *extra[:63], *held[:256]]
    data = [dict(id=i, audio_seconds=1., translation_device="cpu", words=3,
                 recognized_sha256="original", translation="今天上课", reference="今天上课",
                 edits=0, segments=1) for i in ids]
    report = dict(fleurs=data, manifest_sha256="fixed", smart_segments=True, valley_window_blocks=None,
                  version="before")
    return bench, report, deepcopy(report)


def test_pair_availability_and_locked_reference_split(study):
    bench, left, right = study
    right["fleurs"][0].update(translation="明天上课")
    right["fleurs"][-1].update(edits=1, recognized_sha256="changed")
    result = bench.compare(left, right)
    assert result["all"]["samples"] == 343
    assert result["development"]["samples"] == 87
    new = result["holdout"]
    assert new["samples"] == 256 and new["translation_changes"] == 0
    assert new["asr_changes"] == 1 and new["after"]["wer"] == 1 / (256 * 3)
    assert new["before"]["chrF"] == new["after"]["chrF"]
    assert result["development"]["after"]["chrF"] < result["development"]["before"]["chrF"]
    assert "今天" not in str(result)


@pytest.mark.parametrize("key,value", [
    ("reference", "另一个参考"), ("id", "other"), ("translation", "   "),
    ("audio_seconds", 1.8), ("words", 5), ("translation_device", "Vulkan0"),
])
def test_incomparable_recordings_fail(study, key, value):
    bench, left, right = study
    right["fleurs"][0][key] = value
    with pytest.raises(ValueError):
        bench.compare(left, right)


def test_manifest_change_or_missing_recording_fails(study):
    bench, left, right = study
    with pytest.raises(ValueError):
        bench.compare(left, dict(right, manifest_sha256="other"))
    right["fleurs"].pop()
    with pytest.raises(ValueError):
        bench.compare(left, right)
