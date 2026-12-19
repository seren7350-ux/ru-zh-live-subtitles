import json

import pytest
import math

from live_subtitles.preferences import Preferences, validated
from live_subtitles.gui.workarea import fit_rectangle, positioned, client_placement_area


def test_preferences_round_trip_excludes_session_and_invalid_values(tmp_path):
    store = Preferences(tmp_path / "preferences.json")
    store.save({"opacity": 0, "text_opacity": 0, "show_russian": False, "auto_start": False,
                "text_outline": True, "window_rect": [-1800, 40, 900, 44],
                "microphone_name": "Microphone", "listening": True,
                "entries": ["private caption"], "chinese_font_size": 999})
    assert store.load() == {"opacity": 0.0, "text_opacity": 0.0,
                            "show_russian": False, "text_outline": True, "auto_start": False,
                            "window_rect": [-1800, 40, 900, 44], "microphone_name": "Microphone"}
    assert validated({"window_rect": [-1800, 40, 900, 0]}) == {"window_rect": [-1800, 40, 900, 0]}
    assert "private" not in store.path.read_text()
    assert not store.path.with_suffix(".json.new").exists()


def test_device_preferences_survive_round_trip_but_never_feed_invalid_text_to_tk(tmp_path):
    store = Preferences(tmp_path / "preferences.json")
    device = {"microphone_name": "Микрофон 🎤", "microphone_host_api": "Windows WASAPI"}
    store.save(device)
    assert store.load() == device
    store.save({"microphone_name": "a\ud802", "microphone_host_api": "a\0b"})
    assert store.load() == {}
    store.path.write_text('{"version":true,"preferences":{}}')
    with pytest.raises(ValueError):
        store.load()


def test_invalid_preferences_never_execute_or_accept_nonfinite_values(tmp_path):
    assert validated({"opacity": math.nan, "text_opacity": math.inf,
                      "topmost": "false", "window_rect": [0, 0, 1, 1]}) == {}
    store = Preferences(tmp_path / "preferences.json")
    assert store.load() == {}
    store.path.write_text('{"version":2,"preferences":{}}')
    with pytest.raises(ValueError):
        store.load()
    assert json.loads(store.path.read_text())["version"] == 2


def test_malformed_preferences_cannot_crash_startup_or_overwrite_original(tmp_path):
    store = Preferences(tmp_path / "preferences.json")
    malformed = "[" * 10000 + "]" * 10000
    store.path.write_text(malformed, encoding="utf-8")
    with pytest.raises(ValueError):
        store.load()
    assert store.path.read_text(encoding="utf-8") == malformed


def test_ui_language_is_validated_and_persisted(tmp_path):
    store = Preferences(tmp_path / "preferences.json")
    for language in ("en", "zh", "ru"):
        store.save({"ui_language": language})
        assert store.load() == {"ui_language": language}
    assert validated({"ui_language": "unexpected"}) == {}


def test_preferences_accept_bom_but_reject_invalid_payload_or_transient_height(tmp_path):
    store = Preferences(tmp_path / "settings.json")
    store.path.write_text('{"version":1,"preferences":{"opacity":0.4}}', encoding="utf-8-sig")
    assert store.load() == {"opacity": .4}
    assert validated({"window_rect": [10, 20, 800, 1]}) == {}
    store.path.write_text('{"version":1,"preferences":[]}', encoding="utf-8")
    with pytest.raises(ValueError, match="object"):
        store.load()


def test_save_failure_preserves_original_and_removes_temporary_file(tmp_path, monkeypatch):
    import os

    store = Preferences(tmp_path / "settings.json")
    store.save({"opacity": .4})

    def fail(*_):
        raise PermissionError("locked")

    monkeypatch.setattr(os, "replace", fail)
    with pytest.raises(PermissionError):
        store.save({"opacity": .8})
    assert list(tmp_path.iterdir()) == [store.path]
    assert store.load() == {"opacity": .4}


def test_position_presets_use_negative_monitor_workarea():
    area = (-1920, 0, 1920, 1040)
    assert positioned((-1800, 300, 900, 280), area, "top") == (-1410, 20, 900, 280)
    assert positioned((-1800, 300, 900, 280), area, "bottom") == (-1410, 740, 900, 280)


def test_disconnected_monitor_geometry_is_recovered():
    assert fit_rectangle((-1800, 800, 900, 280), (0, 0, 1280, 680)) == (0, 400, 900, 280)
    assert fit_rectangle((3000, 3000, 1900, 1200), (0, 0, 1280, 680)) == (0, 0, 1280, 680)


@pytest.mark.parametrize("monitor", [0, 1])
def test_monitor_disappearing_during_layout_uses_fallback(monkeypatch, monitor):
    from types import SimpleNamespace
    from live_subtitles.gui import workarea

    monkeypatch.setattr(workarea, "os", SimpleNamespace(name="nt"))
    monkeypatch.setattr(workarea, "_monitor_api", lambda: (lambda *_: monitor, lambda *_: 0))
    assert workarea.work_area((-1200, 0, 700, 200), (1320, 810)) == (0, 0, 1320, 810)


def test_framed_placement_reserves_title_and_border():
    from types import SimpleNamespace
    window = SimpleNamespace(winfo_x=lambda:100, winfo_y=lambda:200,
                             winfo_rootx=lambda:108, winfo_rooty=lambda:231)
    area = client_placement_area(window, (0, 0, 1280, 680), framed=True)
    assert area == (0, 0, 1264, 641)
    x, y, width, height = positioned((100, 200, 900, 280), area, 'bottom')
    assert y + height + 39 <= 680
    assert client_placement_area(window, (0, 0, 1280, 680), framed=False) == (0, 0, 1280, 680)
