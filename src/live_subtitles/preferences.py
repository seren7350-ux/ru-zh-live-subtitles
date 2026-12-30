"""Versioned user preferences. Session state and subtitle content are never stored."""
from __future__ import annotations

import json
import os
import re
from dataclasses import asdict
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any

from .caption_options import CaptionOptions
from .runtime_paths import user_data_directory
from .translation.devices import MODES

BOOL_FIELDS = (
    "show_russian", "topmost", "borderless", "toolbar_visible", "text_outline", "auto_outline_color",
    "auto_start",
)
COLOR_FIELDS = ("text_color", "outline_color")
NUM_FIELDS = {"opacity": (0, 1), "text_opacity": (0, 1),
              "chinese_font_size": (16, 72), "russian_font_size": (10, 48)}


def validated(values: Any) -> dict[str, Any]:
    if not isinstance(values, dict):
        return {}
    result = {key: values[key] for key in BOOL_FIELDS if type(values.get(key)) is bool}
    if isinstance(values.get("captions"), dict):
        result["captions"] = asdict(CaptionOptions.load(values["captions"]))
    for key, (minimum, maximum) in NUM_FIELDS.items():
        value = values.get(key)
        if isinstance(value, (int, float)) and not isinstance(value, bool) and minimum <= value <= maximum:
            result[key] = int(value) if "font_size" in key else float(value)
    for key in COLOR_FIELDS:
        value = values.get(key)
        if isinstance(value, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", value):
            result[key] = value.lower()
    for key in ("main_rect", "window_rect"):
        rect = values.get(key)
        if (isinstance(rect, list) and len(rect) == 4 and all(type(n) is int for n in rect)
                and all(abs(n) <= 100000 for n in rect) and rect[2] >= 520
                and (rect[3] > 1 or (key == "window_rect" and rect[3] == 0))):
            result[key] = rect
    if values.get("ui_language") in ("en", "zh", "ru"):
        result["ui_language"] = values["ui_language"]
    if values.get("translation_mode") in MODES:
        result["translation_mode"] = values["translation_mode"]
    for key in ("microphone_name", "microphone_host_api"):
        label = values.get(key)
        if isinstance(label, str) and len(label) <= 1000 and not re.search(r"[\0\ud800-\udfff]", label):
            result[key] = label
    return result


class Preferences:
    def __init__(self, path: Path | None = None) -> None:
        self.path = path or user_data_directory() / "preferences.json"

    def load(self) -> dict[str, Any]:
        try:
            if self.path.stat().st_size > 1_048_576:
                raise ValueError("Invalid preferences size")
            document = json.loads(self.path.read_text(encoding="utf-8-sig"))
        except FileNotFoundError:
            return {}
        except RecursionError as exc:
            raise ValueError("Preferences are nested too deeply") from exc
        version = document.get("version") if isinstance(document, dict) else None
        if type(version) is not int or version != 1:
            raise ValueError("Unsupported preferences format")
        if not isinstance(document.get("preferences"), dict):
            raise ValueError("Invalid preferences object")
        return validated(document["preferences"])

    def save(self, values: dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {"version": 1, "preferences": validated(values)}
        temporary = NamedTemporaryFile(mode="w", encoding="utf-8", dir=self.path.parent,
                                      prefix=self.path.name + ".", suffix=".new", delete=False)
        try:
            with temporary as stream:
                json.dump(payload, stream, ensure_ascii=False, indent=2)
                stream.write("\n")
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary.name, self.path)
        finally:
            Path(temporary.name).unlink(missing_ok=True)
