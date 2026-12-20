"""Caption preferences. Only the acoustic options are copied to the worker."""
from __future__ import annotations

from dataclasses import asdict, dataclass, replace
from typing import Any


MODES = ("live", "reading", "study")
LAYOUTS = ("single", "double")
LONG_TEXT = ("scroll", "pages")


@dataclass(frozen=True)
class CaptionOptions:
    mode: str = "live"
    layout: str = "double"
    long_text: str = "pages"
    strict: bool = False
    separate_preview: bool = False
    preview_label: bool = True
    smart_segments: bool = True
    adaptive: bool = True
    pretranslate: bool = True
    show_latency: bool = False
    backlog_hint: bool = True
    min_hold: float = 1.5
    catchup_after: float = 3.0

    @property
    def aligned(self) -> bool:
        return self.strict or self.mode == "study"

    @property
    def paginated(self) -> bool:
        return self.layout == "double" or self.long_text == "pages"

    def for_mode(self, mode: str) -> CaptionOptions:
        if mode not in MODES:
            raise ValueError("Unknown caption mode")
        if self.mode == mode:
            return self
        # A preset changes presentation only. Preserve the user's alignment
        # preference when entering and leaving the always-aligned Study mode.
        return replace(self, mode=mode, layout="single" if mode == "reading" else "double",
                       long_text="scroll" if mode == "reading" else "pages")

    def updated(self, name: str, value: Any) -> CaptionOptions:
        if name == "mode":
            return self.for_mode(value)
        if name == "layout" and value == "double":
            return replace(self, layout="double", long_text="pages")
        if name == "long_text" and value == "scroll":
            return replace(self, layout="single", long_text="scroll")
        return replace(self, **{name: value})

    @classmethod
    def load(cls, values: Any, *, legacy: bool = False) -> CaptionOptions:
        if not isinstance(values, dict):
            return cls().for_mode("reading") if legacy else cls()
        mode = values.get("mode")
        base = cls().for_mode(mode) if mode in MODES else cls()
        valid: dict[str, Any] = {}
        for name, default in asdict(base).items():
            if type(default) is bool and type(values.get(name)) is bool:
                valid[name] = values[name]
        for name, minimum, maximum in (("min_hold", 1, 4), ("catchup_after", 2, 8)):
            number = values.get(name)
            if isinstance(number, (float, int)) and not isinstance(number, bool) and minimum <= number <= maximum:
                valid[name] = float(number)
        for name, choices in (("layout", LAYOUTS), ("long_text", LONG_TEXT)):
            if values.get(name) in choices:
                valid[name] = values[name]
        options = replace(base, **valid)
        if options.layout == "double" and options.long_text == "scroll":
            options = replace(options, long_text="pages")
        return options
