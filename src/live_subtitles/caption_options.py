"""Classroom preferences shared with the worker and the overlay."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

LAYOUTS = ("single", "double")


@dataclass(frozen=True)
class CaptionOptions:
    layout: str = "double"
    smart_segments: bool = True
    pretranslate: bool = True

    @classmethod
    def load(cls, values: Any) -> CaptionOptions:
        """Keep explicit layout/engine choices. Ignore all retired presentation fields."""
        if not isinstance(values, dict):
            return cls()
        layout = values.get("layout")
        return cls(layout=layout if layout in LAYOUTS else "double",
                   smart_segments=values.get("smart_segments") is not False,
                   pretranslate=values.get("pretranslate") is not False)
