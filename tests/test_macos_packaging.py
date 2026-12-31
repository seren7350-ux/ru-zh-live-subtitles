"""Host-independent checks for the macOS distribution policy and model whitelist."""
from __future__ import annotations

import importlib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SIGNATURE = """Authority=Developer ID Application: Example (ABCDEFGHIJ)
TeamIdentifier=ABCDEFGHIJ
Timestamp=1 Jan 2026
CodeDirectory v=20500 flags=0x10000(runtime)
"""
POLICY = "accepted\nsource=Notarized Developer ID\n"


def test_local_signature_is_never_mistaken_for_distribution(monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "packaging/macos"))
    classify = importlib.import_module("signing").classify
    local = "CodeDirectory v=20400 flags=0x2(adhoc)\nSignature=adhoc\nTeamIdentifier=not set"
    assert classify(local, 3, "rejected").adhoc
    assert not classify(local, 0, POLICY).distributable
    assert not classify(SIGNATURE, 3, POLICY).distributable
    assert not classify(SIGNATURE, 0, "accepted\nsource=Developer ID\n").distributable
    assert classify(SIGNATURE, 0, POLICY).distributable
    for line in SIGNATURE.splitlines():
        assert not classify(SIGNATURE.replace(line, ""), 0, POLICY).distributable


def test_reuse_never_copies_application_code_or_unlisted_files(monkeypatch, tmp_path):
    monkeypatch.syspath_prepend(str(ROOT / "packaging/macos"))
    prepare = importlib.import_module("prepare")
    bundle = tmp_path / "previous app.app"
    assets = bundle / "Contents/Resources/assets"
    assets.mkdir(parents=True)
    (assets / "model.gguf").write_bytes(b"fixture")
    (assets / "unlisted.dylib").write_bytes(b"not a model")
    (assets / "manifest.json").write_bytes(b"untrusted")
    staging = tmp_path / "staging"
    groups = {"sample": ["model.gguf"]}
    prepare.reuse_models(bundle, staging, groups)
    assert list(staging.iterdir()) == [staging / "model.gguf"]
    assert (staging / "model.gguf").read_bytes() == b"fixture"
    with pytest.raises(ValueError, match="Unexpected model or license data"):
        prepare.verify_groups([{"path": "model.gguf", "sha256": "0" * 64}],
                              {"gigaam-v4-fp32": ["model.gguf"]})
