"""Pure subtitle overlay state, independent of Tkinter and model runtimes."""

from __future__ import annotations

from dataclasses import dataclass

from .reading import MAX_PENDING, ReadingQueue
from ..caption_options import CaptionOptions
from ..translation.devices import TranslationRuntime


DEFAULT_OPACITY = 0.88
DEFAULT_CHINESE_FONT_SIZE = 34
DEFAULT_RUSSIAN_FONT_SIZE = 20
DEFAULT_RUSSIAN_COLOR = "#d8dbe2"
DEFAULT_CHINESE_COLOR = "#ffffff"
DEFAULT_OUTLINE_COLOR = "#000000"
POSITION_PRESETS = ("top", "bottom", "floating")
SRT_SKIPPED = "An invalid SRT cue was skipped. Recording continues."


@dataclass(frozen=True)
class SubtitleEntry:
    index: int
    russian_text: str
    chinese_text: str
    received_at: float
    russian_latency_seconds: float | None
    chinese_latency_seconds: float | None
    start_seconds: float | None = None
    end_seconds: float | None = None


class SubtitleViewState:
    """One paired translation, a bounded FIFO and the active recognizer text."""

    def __init__(
        self,
        *,
        opacity: float = DEFAULT_OPACITY,
        background_opacity: float | None = None,
        text_opacity: float = 1.0,
        text_outline: bool = False,
        text_color: str | None = None,
        outline_color: str = DEFAULT_OUTLINE_COLOR,
        auto_outline_color: bool = False,
        toolbar_visible: bool = True,
        auto_start: bool = True,
        chinese_font_size: int = DEFAULT_CHINESE_FONT_SIZE,
        russian_font_size: int = DEFAULT_RUSSIAN_FONT_SIZE,
        show_russian: bool = False,
        topmost: bool = True,
        borderless: bool = True,
        position: str = "bottom",
        captions: CaptionOptions | None = None,
    ) -> None:
        if background_opacity is not None:
            opacity = background_opacity
        if not 0.0 <= opacity <= 1.0:
            raise ValueError("Background opacity must be between 0 and 1.")
        if not 0.0 <= text_opacity <= 1.0:
            raise ValueError("Text opacity must be between 0 and 1.")
        if not 16 <= chinese_font_size <= 72:
            raise ValueError("Chinese font size must be between 16 and 72.")
        if not 10 <= russian_font_size <= 48:
            raise ValueError("Russian font size must be between 10 and 48.")
        if position not in POSITION_PRESETS:
            raise ValueError(f"Position must be one of: {', '.join(POSITION_PRESETS)}.")
        self.ui_language = "en"
        self.opacity = opacity
        self.text_opacity = text_opacity
        self.text_outline = text_outline
        # An unset text color preserves the two shades used by older preferences.
        self.text_color = text_color
        self.outline_color = outline_color
        self.auto_outline_color = auto_outline_color
        self.toolbar_visible = toolbar_visible
        self.auto_start = auto_start
        self.checking_assets = False
        self.translation_mode = "auto"
        self.translation_runtime: TranslationRuntime | None = None
        self.chinese_font_size = chinese_font_size
        self.russian_font_size = russian_font_size
        self.show_russian = show_russian
        self.topmost = topmost
        self.borderless = borderless
        self.position = position
        self.status = "Ready"
        self.settings_visible = False
        self.listening = False
        self.preparing = False
        self.stopping = False
        self.latest_error = ""
        self.srt_path = ""
        self.srt_error = ""
        self._last_translation = 0
        self._last_source = 0
        self._cleared_through = 0
        self._source = ""
        self._waiting_sources: dict[int, str] = {}
        self.preview = ""
        self.captions = captions or CaptionOptions()
        self.reading = ReadingQueue()

    @property
    def background_opacity(self) -> float:
        return self.opacity

    @background_opacity.setter
    def background_opacity(self, value: float) -> None:
        # Keep the original opacity attribute/CLI alias compatible.
        self.opacity = value

    @property
    def effective_outline_color(self) -> str:
        if not self.auto_outline_color:
            return self.outline_color
        color = self.text_color or DEFAULT_CHINESE_COLOR
        channels = [int(color[i:i + 2], 16) / 255 for i in (1, 3, 5)]
        linear = [
            channel / 12.92 if channel <= 0.04045 else ((channel + 0.055) / 1.055) ** 2.4
            for channel in channels
        ]
        luminance = sum(weight * channel for weight, channel in zip((0.2126, 0.7152, 0.0722), linear))
        black_contrast = (luminance + 0.05) / 0.05
        white_contrast = 1.05 / (luminance + 0.05)
        return "#000000" if black_contrast >= white_contrast else "#ffffff"

    @property
    def visible_entry(self) -> SubtitleEntry | None:
        return self.reading.leading or self.reading.current

    @property
    def russian_line(self) -> str:
        # Give immediate feedback before the first translation. Thereafter
        # never pair a new partial with an older Chinese page.
        if shown := self.visible_entry:
            return shown.russian_text
        return self.preview or self._source

    @property
    def chinese_line(self) -> str:
        return shown.chinese_text if (shown := self.visible_entry) else ""

    @property
    def visible_ids(self) -> tuple[int, int]:
        shown = self.visible_entry
        if shown:
            return shown.index, shown.index
        return (self._last_source + int(bool(self.preview)) if self.russian_line else 0), 0

    def confirm_source(self, index: int, text: str) -> bool:
        if index <= self._last_source:
            return False
        self._last_source = index
        self._source = text
        # Recognition can be a few cues ahead of a slow translation. Keep
        # only unpaired confirmations, in order, for optional early display.
        # The final event always carries the complete pair independently.
        if len(self._waiting_sources) >= MAX_PENDING:
            self._waiting_sources.pop(next(iter(self._waiting_sources)))
        self._waiting_sources[index] = text
        self.preview = ""
        return True

    def waiting_words(self, index: int) -> int:
        return len(self._waiting_sources.get(index, "").split())

    @property
    def awaiting_translation(self) -> bool:
        return bool(self._waiting_sources)

    def show_clause(self, index: int, text: str, now: float) -> None:
        """Only pair a prefix with its own already confirmed, uncleared source."""
        queue = self.reading
        source = self._waiting_sources.get(index)
        if (not source or index != next(iter(self._waiting_sources))
                or index <= max(self._cleared_through, self._last_translation)
                or not text or queue.leading or queue.pending or not queue.due(now)):
            return
        queue.leading = SubtitleEntry(index, source, text, now, None, None)
        queue.leading_since = None

    def cancel_clause(self, index: int | None = None) -> None:
        if index is None:
            self._waiting_sources.clear()
        else:
            self._waiting_sources.pop(index, None)
        queue = self.reading
        if queue.leading and (index is None or index == queue.leading.index) and not queue.pending:
            queue.leading = None

    def begin_session(self) -> None:
        self.translation_runtime = None
        self.set_status("Preparing models...")
        self._last_translation = self._last_source = 0
        self.clear()
        self.srt_path = ""
        self.srt_error = ""

    def start_stop_label(self, running: bool, *, closing: bool = False) -> str:
        if self.stopping or closing:
            return "Stopping"
        if self.preparing:
            return "Cancel"
        return "Stop" if running else "Start"

    def add_subtitle(self, entry: SubtitleEntry) -> bool:
        if entry.index <= self._last_translation:
            return False
        self._last_translation = entry.index
        if entry.index <= self._cleared_through:
            # Accept a late translation for the SRT without restoring cleared text.
            return True
        if entry.index > self._last_source:
            self.confirm_source(entry.index, entry.russian_text)
        while self._waiting_sources and (first := next(iter(self._waiting_sources))) <= entry.index:
            self._waiting_sources.pop(first)
        self.reading.append(entry)
        self.latest_error = ""
        return True

    def set_segment_error(self, message: str) -> None:
        self.latest_error = message

    def set_status(self, status: str) -> None:
        self.status = status
        self.preparing = status.startswith(("Preparing", "Models ready"))
        self.listening = status.startswith("Listening")
        self.stopping = status.startswith("Stopping")
        if not (self.preparing or self.listening):
            self.translation_runtime = None

    def clear(self) -> None:
        self._cleared_through = self._last_source
        self._waiting_sources.clear()
        self.reading = ReadingQueue()
        self._source = self.preview = ""
        self.latest_error = ""

    def set_position(self, position: str) -> None:
        if position not in POSITION_PRESETS:
            raise ValueError(f"Position must be one of: {', '.join(POSITION_PRESETS)}.")
        self.position = position
