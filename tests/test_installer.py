from pathlib import Path
import json
import tomllib

ROOT = Path(__file__).resolve().parents[1]


def test_offline_installer_has_one_entry_and_includes_models():
    script = (ROOT/"packaging/offline.iss").read_text("utf8")
    assert "8773A11B-6B74-42AF-85AF-CAD43EB946CF" in script
    assert "SetupArchitecture=x64" in script
    assert "AssetsDir" in script and "RuntimeDir" in script
    assert "ru-zh-subtitles-console" not in script.split("[Files]")[1]
    assert set(ROOT.glob("start*.cmd")) == {ROOT/"start.cmd"}


def test_locked_model_set_and_runtime_are_consistent():
    files = json.loads((ROOT/"packaging/assets-lock.json").read_text())["files"]
    assert [p for p in files if p.endswith(".gguf")] == ["mt/Hy-MT3-1.8B-Q8_0.gguf"]
    assert not any("raw_" in path for path in files)
    deps = tomllib.loads((ROOT/"pyproject.toml").read_text())["project"]["dependencies"]
    assert all(not d.startswith(("torch", "ctranslate2", "transformers")) for d in deps)
