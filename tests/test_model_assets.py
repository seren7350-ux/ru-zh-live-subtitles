import hashlib
import json
import os

import pytest

from live_subtitles.installed_assets import InstalledAssets


def test_absent_manifest_is_reported(tmp_path):
    assert not InstalledAssets(tmp_path).refresh().ready


@pytest.mark.parametrize("damage", ["duplicate", "missing_digest", "nesting", "wrong_type"])
def test_damaged_manifest_fails_the_quick_check_before_loading_models(tmp_path, monkeypatch, damage):
    monkeypatch.setattr("live_subtitles.installed_assets.REQUIRED_FILES", {"model"})
    (tmp_path / "model").write_bytes(b"1")
    entry = {"path": "model", "bytes": 1, "sha256": hashlib.sha256(b"1").hexdigest()}
    entries = [entry]
    if damage == "duplicate":
        entries.append(dict(entry))
    if damage == "missing_digest":
        del entry["sha256"]
    if damage == "wrong_type":
        entry["bytes"] = True
    payload = json.dumps({"format": 1, "files": entries})
    if damage == "nesting":
        payload = "[" * 10000 + "]" * 10000
    (tmp_path / "manifest.json").write_text(payload)
    report = InstalledAssets(tmp_path).refresh()
    assert [item.model_id for item in report.missing_models] == ["manifest.json"]


def test_validation_checks_content_and_confines_files(tmp_path, monkeypatch):
    monkeypatch.setattr("live_subtitles.installed_assets.REQUIRED_FILES", {"test.onnx"})
    model = tmp_path / "test.onnx"
    model.write_bytes(b"old")
    entry = {"path": model.name, "bytes": 3, "sha256": hashlib.sha256(b"old").hexdigest()}
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps({"format": 1, "files": [entry]}))
    assets = InstalledAssets(tmp_path)
    assert assets.refresh(verify=True).ready
    stamp = model.stat().st_mtime_ns
    model.write_bytes(b"new")
    # Same-size writes can share a timestamp on Windows CI.
    os.utime(model, ns=(stamp, stamp))
    assert model.stat().st_mtime_ns == stamp
    assert not assets.refresh(verify=True).ready
    entry["path"] = "../outside"
    manifest.write_text(json.dumps({"format": 1, "files": [entry]}))
    assert not assets.refresh().ready
