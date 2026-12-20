"""Tkinter rendering and persistent controls for the subtitle overlay."""

from __future__ import annotations

import sys
import time
from dataclasses import dataclass
from typing import Any, Callable

from . import artwork
from . import settings_theme as theme
from .guidance import SessionClock, Stage, Tooltips, issue_action
from .runtime_view import runtime_label
from .i18n import translate
from .settings_panel import MicrophonePanelCallbacks, ModelPanelCallbacks, SettingsPanel
from .workarea import window_placement
from .commands import bind_caption_commands, bind_start_stop
from .window_coordinator import WindowCoordinator
from .state import SubtitleViewState
from .single_line import SingleLineSubtitleView, single_line_text
from .windows_taskbar import WindowsTaskbar, bind_window_lifecycle


STATUS_COLORS = {
    "Preparing": theme.AMBER,
    "Models ready": "#f6c85f",
    "Listening": theme.GREEN,
    "Stopping": "#f6c85f",
    "Stopped": "#b0b0b0",
    "Fatal error": "#ff6b6b",
    "Ready": "#b0b0b0",
}

MIN_WINDOW_WIDTH = 520
MIN_WINDOW_HEIGHT = 1
RESIZE_BORDER_PIXELS = 7
RESIZE_DIRECTIONS = frozenset({"n", "s", "e", "w", "ne", "nw", "se", "sw"})
RESIZE_CURSORS = {
    "n": "sb_v_double_arrow",
    "s": "sb_v_double_arrow",
    "e": "sb_h_double_arrow",
    "w": "sb_h_double_arrow",
    "ne": "top_right_corner",
    "nw": "top_left_corner",
    "se": "bottom_right_corner",
    "sw": "bottom_left_corner",
}


def configure_window_resizing(root: Any, minimum_width: int = MIN_WINDOW_WIDTH) -> None:
    """Enable native decorated resizing and enforce the shared minimum size."""

    root.minsize(minimum_width, MIN_WINDOW_HEIGHT)
    root.resizable(True, True)


def resize_direction_at(
    x: int,
    y: int,
    *,
    width: int,
    height: int,
    border: int = RESIZE_BORDER_PIXELS,
) -> str | None:
    """Return the borderless resize direction under a root-relative pointer."""

    if width <= 0 or height <= 0 or border <= 0:
        return None
    horizontal = "w" if x < border else "e" if x >= width - border else ""
    vertical = "n" if y < border else "s" if y >= height - border else ""
    direction = vertical + horizontal
    return direction or None


def resized_geometry(
    *,
    x: int,
    y: int,
    width: int,
    height: int,
    direction: str,
    delta_x: int,
    delta_y: int,
    minimum_width: int = MIN_WINDOW_WIDTH,
    minimum_height: int = MIN_WINDOW_HEIGHT,
) -> tuple[int, int, int, int]:
    """Calculate clamped x/y/width/height for one of eight resize directions."""

    if direction not in RESIZE_DIRECTIONS:
        raise ValueError(f"Unsupported resize direction: {direction}")
    new_x, new_y = int(x), int(y)
    new_width, new_height = int(width), int(height)
    if "w" in direction:
        new_width = max(minimum_width, width - delta_x)
        new_x = x + (width - new_width)
    elif "e" in direction:
        new_width = max(minimum_width, width + delta_x)
    if "n" in direction:
        new_height = max(minimum_height, height - delta_y)
        new_y = y + (height - new_height)
    elif "s" in direction:
        new_height = max(minimum_height, height + delta_y)
    return new_x, new_y, new_width, new_height


@dataclass(frozen=True)
class ResizeSession:
    """Pointer and window geometry captured at the start of a borderless resize."""

    direction: str
    pointer_x: int
    pointer_y: int
    window_x: int
    window_y: int
    window_width: int
    window_height: int


def position_coordinates(
    *,
    screen_width: int,
    screen_height: int,
    window_width: int,
    window_height: int,
    preset: str,
    current_x: int = 0,
    current_y: int = 0,
    bottom_safe_distance: int = 70,
) -> tuple[int, int]:
    """Calculate a primary-screen preset without reserving system workspace."""

    if preset not in {"top", "bottom", "floating"}:
        raise ValueError("Position must be one of: top, bottom, floating.")
    if preset == "floating":
        return current_x, current_y
    x = max(0, (screen_width - window_width) // 2)
    if preset == "top":
        return x, 20
    return x, max(0, screen_height - window_height - bottom_safe_distance)


class OverlayRenderer:
    """Render subtitles without touching focus or window-manager state."""

    def __init__(
        self,
        root: Any,
        *,
        status_widget: Any,
        error_widget: Any | None = None,
        russian_widget: Any | None = None,
        chinese_widget: Any | None = None,
        subtitle_view: SingleLineSubtitleView | None = None,
    ) -> None:
        if subtitle_view is None and (russian_widget is None or chinese_widget is None):
            raise ValueError("Subtitle widgets or a single-line subtitle view are required.")
        self.root = root
        self.status_widget = status_widget
        self.russian_widget = russian_widget
        self.chinese_widget = chinese_widget
        self.subtitle_view = subtitle_view
        self.error_widget = error_widget
        self._drag_offset = (0, 0)
        self.stage: Stage | None = None

    def render(self, state: SubtitleViewState) -> None:
        status_prefix = state.status.split("...", 1)[0]
        self.status_widget.config(
            text=translate("Listening" if state.status.startswith("Listening...") else state.status, state.ui_language),
            foreground=STATUS_COLORS.get(status_prefix, "#b0b0b0"),
        )
        if self.error_widget is not None:
            self.error_widget.config(text=translate(state.latest_error or state.srt_error, state.ui_language))
        self.render_captions(state)

    def render_captions(self, state: SubtitleViewState) -> None:
        show_source = state.show_russian or state.captions.mode == "study"
        russian = state.russian_line if show_source else ""
        chinese = state.chinese_line
        preview = state.preview_line if show_source else ""
        source, target = state.visible_ids
        dim = bool(russian and not state.aligned and (source != target or state.live_source[2]))
        if (dim or preview) and state.captions.preview_label:
            label = translate("Recognizing" if state.live_source[2] else "Translating", state.ui_language)
            if preview:
                preview = f"{label} · {preview}"
            elif self.subtitle_view is not None:
                russian = f"{label} · {russian}"
        if self.stage is not None:
            self.stage.set_presence(bool(
                state.toolbar_visible and state.opacity and state.text_opacity and
                not russian and not chinese and not preview and not state.entries
            ))
        if self.subtitle_view is not None:
            self.subtitle_view.render_lines(
                russian, chinese, cue_ids=state.visible_ids,
                waiting=bool(state.reading.pending),
                show_russian=show_source,
                options=state.captions, extra_preview=preview, dim_source=dim, paused=state.reading.paused,
                russian_font_size=state.russian_font_size,
                chinese_font_size=state.chinese_font_size,
                text_opacity=state.text_opacity,
                text_outline=state.text_outline,
                text_color=state.text_color,
                outline_color=state.effective_outline_color,
            )
        else:
            assert self.russian_widget is not None
            assert self.chinese_widget is not None
            self.russian_widget.config(
                text=single_line_text(russian),
                font=("Segoe UI", state.russian_font_size),
            )
            self.chinese_widget.config(
                text=single_line_text(chinese),
                font=("Microsoft YaHei UI", state.chinese_font_size, "bold"),
            )

    def begin_drag(self, event: Any) -> None:
        self._drag_offset = (
            int(event.x_root) - int(self.root.winfo_x()),
            int(event.y_root) - int(self.root.winfo_y()),
        )

    def drag(self, event: Any) -> None:
        x = int(event.x_root) - self._drag_offset[0]
        y = int(event.y_root) - self._drag_offset[1]
        self.root.geometry(f"+{x}+{y}")


class SubtitleOverlay:
    """One subtitle root, one persistent control bar, and one optional settings panel."""

    def __init__(
        self,
        root: Any,
        state: SubtitleViewState,
        *,
        on_start: Callable[[], None],
        on_stop: Callable[[], None],
        on_clear: Callable[[], None],
        on_exit: Callable[[], None],
        microphone: MicrophonePanelCallbacks | None = None,
        models: ModelPanelCallbacks | None = None,
        on_open_subtitles: Callable[[], None] | None = None,
    ) -> None:
        import tkinter as tk

        self.tk = tk
        self.root = root
        self.state = state
        self.on_start = on_start
        self.on_stop = on_stop
        self.on_clear = on_clear
        self.on_exit = on_exit
        self.microphone_callbacks = microphone
        self.model_callbacks = models
        self.on_open_subtitles = on_open_subtitles
        self.on_restore_defaults: Callable[[str], None] | None = None
        self.on_open_logs: Callable[[], None] | None = None
        self.on_dump_threads: Callable[[], bool] | None = None
        self._session_controls: tuple[object, ...] | None = None
        self.running = False
        self.closing = False
        self.settings_panel: SettingsPanel | None = None
        self._dragging = False
        self._drag_origin: tuple[int, int] | None = None
        self._drag_moved = False
        self._focus_recovery_ready = True
        self._context_pressed = False
        self._initial_fit_pending = True
        self._resize_session: ResizeSession | None = None
        self._window_width = max(640, int(self.root.winfo_screenwidth() * 0.8))
        self._last_root_size = (1, 1)

        from tkinter import ttk
        self.ui = ui = theme.install(ttk, root, tk)
        ui.language(state.ui_language)
        px = ui.px
        self.hints = Tooltips(ui, state)
        self.root.title(translate("Live Subtitles", state.ui_language))
        self.root.iconphoto(True, *(ui.image(artwork.app_icon, size) for size in (16, 24, 32, 48, 64)))
        self.root.configure(background="#111318")
        self.root.protocol("WM_DELETE_WINDOW", on_exit)
        from .workarea import work_area, positioned
        initial = (0, 0, self._window_width, 1)
        area = work_area(initial, (root.winfo_screenwidth(), root.winfo_screenheight()))
        x, y, self._window_width, _ = positioned(initial, area, state.position)
        self.root.geometry(f"+{x}+{y}")
        self.minimum_width = max(MIN_WINDOW_WIDTH, px(176))
        configure_window_resizing(self.root, self.minimum_width)
        self.root.attributes("-topmost", bool(state.topmost))
        self.root.attributes("-alpha", float(state.opacity))
        self.root.overrideredirect(bool(state.borderless))
        start_withdrawn = sys.platform == "win32" and state.borderless
        if start_withdrawn:
            self.root.withdraw()

        self.control_bar = tk.Frame(root, background=theme.BAR, height=px(49))
        self.control_bar.pack(fill="x", side="bottom")
        self._toolbar_packed = True
        self.control_bar.pack_propagate(False)
        tk.Frame(self.control_bar, background="#2b2e36", height=1).pack(side="top", fill="x")
        # Reserve the primary action and the tools before wrapping or eliding
        # device names. Stop and Settings must remain reachable at every width.
        self.start_stop_button = ui.button(self.control_bar, "Start", self._start_stop, glyph="play",
                                           base=theme.BAR, kind="primary")
        self.start_stop_button.pack(side="left", padx=(px(12), px(10)))
        self.hints.bind(self.start_stop_button, shortcut="F8")
        self.actions = tk.Frame(self.control_bar, background=theme.BAR)
        self.actions.pack(side="right", padx=(px(4), px(10)))
        self.runtime_button = ui.button(self.actions, "", lambda: self._show_page("Diagnostics"),
                                        kind="quiet", base=theme.BAR, small=True)
        self.hints.bind(self.runtime_button, lambda: runtime_label(state.translation_runtime, state.ui_language))
        self.recent_button = self._control_button("Recent captions", self.show_recent, "history")
        self.pin_button = self._control_button("Pinned", self.toggle_topmost, "pin")
        self.settings_button = self._control_button("Settings", self.toggle_settings_panel, "settings")
        self.more_button = self._control_button("More", self._show_more, "more")
        self._tool_sizes: tuple | None = None
        self._compact_tools = False
        self._status_text = ""
        self.display_clock = time.perf_counter
        self.on_jump: Callable[[], None] | None = None
        self.control_bar.bind("<Configure>", self._fit_toolbar)
        self.status = tk.Label(self.control_bar, background=theme.BAR, foreground=theme.MUTED,
                               padx=0, pady=0, anchor="w", font=ui.small)
        self.status.pack(side="left")
        self.time_label = tk.Label(self.control_bar, background=theme.BAR, foreground=theme.MUTED,
                                   padx=0, pady=0, font=ui.small)
        self.time_label.pack(side="left", padx=(px(8), 0))
        self.clock = SessionClock(self.time_label)
        self.hints.bind(self.status, lambda: state.status)
        self._device_text = ""
        self.input_space = tk.Frame(self.control_bar, background=theme.BAR, height=px(40))
        self.input_space.pack_propagate(False)
        self.input_space.bind("<Configure>", self._fit_device)
        self.input_button = ui.button(self.input_space, "Microphone", self.show_input,
                                      kind="quiet", base=theme.BAR, glyph="mic", small=True)
        self.input_button.pack(side="left")
        self.hints.bind(self.input_button, self._device_name)
        self.pause_button = ui.button(self.actions, "Pause display", lambda: self.caption_action("pause"),
                                      glyph="pause", kind="tool", base=theme.BAR, icon_only=True)
        self.hints.bind(self.pause_button, shortcut="F9")
        self.caption_button = ui.button(self.control_bar, "", self._caption_button_action,
                                        kind="link", base=theme.BAR, small=True)
        self.hints.bind(self.caption_button, self._caption_hint)
        self._caption_status: tuple | None = None
        self.more_menu = tk.Menu(root, tearoff=False, background=theme.CARD,
                                 foreground=theme.TEXT, activebackground=theme.SELECTED,
                                 activeforeground=theme.TEXT, borderwidth=0, font=ui.body)

        self.content = tk.Frame(root, background=theme.INK, padx=25, pady=1, highlightthickness=0)
        self.content.pack(fill="both", expand=True)
        self.issue_button = ui.button(self.content, "", self.open_issue, glyph="alert", kind="link",
                                      small=True, base=theme.INK)
        self.hints.bind(self.issue_button, lambda: issue_action(self.state)[0])
        self.subtitle_view = SingleLineSubtitleView(self.content, tk_module=tk)
        self.subtitle_view.container.pack(fill="both", expand=True)
        self._request_caption_width(self._window_width)
        self.subtitle_view.set_background_opacity(state.opacity)
        self.renderer = OverlayRenderer(
            root,
            status_widget=self.status,
            subtitle_view=self.subtitle_view,
        )
        self.renderer.stage = Stage(self.subtitle_view.container, ui)
        self.windows = WindowCoordinator(
            self.root, self.state,
            taskbar=WindowsTaskbar() if sys.platform == "win32" else None,
            caption=lambda: self.subtitle_view,
            settings=self._existing_settings_panel,
            closing=lambda: self.closing,
        )
        self._bind_interactions_once()
        self._sync_toolbar()
        self.render()
        if start_withdrawn:
            self.root.after_idle(self.windows.show_initial_borderless)

    def _show_more(self) -> None:
        # Only rebuild before posting. Live rendering must never mutate a posted menu.
        tr = lambda text: translate(text, self.state.ui_language)
        menu = self.more_menu
        menu.delete(0, "end")
        if self._compact_tools:
            menu.add_command(label=tr("Recent captions"), accelerator="Ctrl+F", command=self.show_recent)
            menu.add_command(label=tr("Unpin" if self.state.topmost else "Always on top"),
                             command=self.toggle_topmost)
            menu.add_separator()
        menu.add_command(label=tr("Clear display"), accelerator="Ctrl+L", command=self.on_clear)
        menu.add_separator()
        if self.running or self.state.reading.current or self.state.reading.paused:
            menu.add_command(label=tr("Resume display" if self.state.reading.paused else "Pause display"),
                             accelerator="F9", command=lambda: self.caption_action("pause"))
            menu.add_command(label=tr("Go live"), accelerator="F10", command=lambda: self.caption_action("latest"))
            menu.add_separator()
        if self._compact_tools:
            menu.add_command(label=tr("Caption behaviour"), command=lambda: self._show_page("Behaviour"))
            menu.add_separator()
        menu.add_command(label=tr("Exit application"), accelerator="Ctrl+Q", command=self.on_exit)
        try:
            self.more_menu.tk_popup(self.more_button.winfo_rootx(),
                                    self.more_button.winfo_rooty())
        finally:
            self.more_menu.grab_release()

    def _control_button(self, text: str, command: Callable[[], None], glyph: str) -> Any:
        ui = self.ui
        button = ui.button(self.actions, text, command, kind="tool", base=theme.BAR, glyph=glyph,
                           icon_only=True)
        button.pack(side="left", padx=ui.px(2))
        if text == "Pinned":
            self.hints.bind(button, lambda: "Unpin" if self.state.topmost else "Always on top")
        else:
            self.hints.bind(button, shortcut={"Recent captions": "Ctrl+F", "Settings": "Ctrl+,"}.get(text, ""))
        return button

    def _fit_toolbar(self, event: Any) -> None:
        self._size_tools(event.width)
        self._sync_caption_controls(event.width)

    def caption_action(self, action: str) -> None:
        if self.closing:
            return
        if action == "pause":
            self.state.pause_display(not self.state.reading.paused, self.display_clock())
        elif action == "latest":
            self.state.go_live(self.display_clock())
            if self.state.reading.jump_requested and self.on_jump is not None:
                self.on_jump()
                return
        else:
            self.state.captions = self.state.captions.for_mode(action)
        self.render()

    def _show_jump(self) -> bool:
        state = self.state
        return bool(state.reading.pending and state.captions.backlog_hint and
                    (state.reading.paused or state.display_wait >= 1.))

    def _caption_button_action(self) -> None:
        if self._show_jump():
            self.caption_action("latest")
        elif self.state.reading.paused:
            self.caption_action("pause")
        else:
            self._show_page("Behaviour")

    def _caption_hint(self) -> str:
        state = self.state
        if self._show_jump():
            return translate("{seconds:.1f}s behind · {count} pending · Go live", state.ui_language).format(
                seconds=state.display_wait, count=len(state.reading.pending)) + "    F10"
        if state.reading.paused:
            return translate("Resume display", state.ui_language) + "    F9"
        return translate("Caption behaviour", state.ui_language)

    def refresh_caption_controls(self) -> None:
        if self.renderer.stage is not None:
            self._sync_caption_controls(self.control_bar.winfo_width())

    def _sync_caption_controls(self, width: int) -> None:
        state, ui = self.state, self.ui
        queue, view = state.reading, self.subtitle_view
        current = queue.current
        paused, jump = queue.paused, self._show_jump()
        signature = (width, state.ui_language, state.captions, self.running, self.closing,
                     paused, jump, len(queue.pending), round(state.display_wait, 1) if jump else 0,
                     current, queue.first_shown_at, view.page_index, view.page_count, state.translation_runtime)
        if signature == self._caption_status:
            return
        self._caption_status = signature
        tr = lambda label: translate(label, state.ui_language)
        if width >= ui.px(365) and (self.running or current or paused):
            self.pause_button.configure(
                text=tr("Resume display" if paused else "Pause display"),
                image=ui.icon("play" if paused else "pause", 18, theme.ACCENT if paused else theme.TEXT),
                style=ui.button_style("tinted" if paused else "tool", theme.BAR),
            )
            if not self.pause_button.winfo_manager():
                self.pause_button.pack(side="left", before=self.recent_button, padx=ui.px(1))
        else:
            self.pause_button.pack_forget()
        label = tr(state.captions.mode.title())
        if view.page_count > 1:
            label += f"  {view.page_index + 1}/{view.page_count}"
        if state.captions.show_latency and current and current.chinese_latency_seconds is not None:
            latency = current.chinese_latency_seconds + max(0., queue.first_shown_at - current.received_at)
            label += " · " + tr("Latency {seconds:.1f}s").format(seconds=latency)
        if paused:
            label = tr("Display paused")
        if jump:
            label = tr("{seconds:.1f}s behind · {count} pending · Go live").format(
                seconds=state.display_wait, count=len(queue.pending))
        # Keep the primary button, settings and device badge accessible at
        # narrow widths. A short jump action still has a full localized hint.
        room = width - self.actions.winfo_reqwidth() - self.start_stop_button.winfo_reqwidth() - ui.px(65)
        if not jump and not paused:
            room -= self.status.winfo_reqwidth() + self.time_label.winfo_reqwidth() + ui.px(16)
        if ui.small.measure(label) > room and jump:
            label = tr("{seconds:.1f}s · {count} · Go live").format(
                seconds=state.display_wait, count=len(queue.pending))
        if ui.small.measure(label) > room and jump:
            label = tr("Go live")
        if ui.small.measure(label) <= room and (width >= ui.px(540) or jump or paused or state.captions.show_latency):
            self.caption_button.configure(text=label, style=ui.button_style(
                "tinted" if jump or paused else "link", theme.BAR, small=True))
            anchor = self.status if jump or paused else self.time_label
            if jump or paused:
                self.caption_button.pack(side="left", before=anchor, padx=(0, ui.px(5)))
            elif anchor.winfo_manager():
                self.caption_button.pack(side="left", after=anchor, padx=(ui.px(8), 0))
            else:
                self.caption_button.pack_forget()
        else:
            self.caption_button.pack_forget()

    def _size_tools(self, width: int) -> None:
        px = self.ui.px
        # Leave room for long Russian actions, an hour-long clock and the device badge.
        wide, short, tiny = width >= px(715), width < px(540), width < px(450)
        clock_fits = width >= px(330)
        compact = width < px(258)
        if compact != self._compact_tools:
            self._compact_tools = compact
            self.start_stop_button.pack_configure(padx=(px(6), px(4)) if compact else (px(12), px(10)))
            self.actions.pack_configure(padx=(px(2), px(6)) if compact else (px(4), px(10)))
            for tool in (self.recent_button, self.pin_button):
                if compact:
                    tool.pack_forget()
                else:
                    tool.pack(side="left", before=self.settings_button, padx=px(2))
        sizes = wide, short, tiny, clock_fits, self.state.stopping, self.closing
        if sizes != self._tool_sizes:
            self._tool_sizes = sizes
            if clock_fits:
                self.time_label.pack(side="left", padx=(px(8), 0), after=self.status)
            else:
                self.time_label.pack_forget()
            for button in (self.recent_button, self.settings_button):
                button.configure(compound="left" if wide else "none")
            for button in (self.pin_button, self.recent_button, self.settings_button, self.more_button):
                button.configure(padding=px(5 if tiny else 8))
            if wide and self.microphone_callbacks is not None:
                self.input_space.pack(side="left", fill="x", expand=True, padx=(px(14), 0))
            else:
                self.input_space.pack_forget()
        if tiny:
            self.start_stop_button.configure(compound="none", padding=px(8))
        else:
            self.start_stop_button.configure(compound="left", padding=(px(14), px(7)))
        self.status.configure(text="●" if short else self._status_text)

    def _device_name(self) -> str:
        if self.state.status.startswith("Listening... "):
            return self.state.status.removeprefix("Listening... ")
        if self.microphone_callbacks is not None:
            devices = self.microphone_callbacks.snapshot()
            if 0 <= devices.selected_position < len(devices.choices):
                return devices.selected.name(self.state.ui_language)
        return translate("Microphone", self.state.ui_language)

    def _fit_device(self, _event: Any = None) -> None:
        room = self.input_space.winfo_width() - self.ui.px(48)
        text = theme.fit_label(self.ui.small, self._device_text, room) if room >= self.ui.px(60) else ""
        self.input_button.configure(text=text)

    def _show_page(self, page: str, *, find: bool = False) -> None:
        if self.closing or self.windows.transition_pending:
            return
        panel = self._existing_settings_panel() or self._create_settings_panel(page)
        panel.select_page(page)
        panel.show()
        if page == "Diagnostics" and panel.diagnostics:
            panel.diagnostics.reveal()
        if find:
            panel.find()

    def show_recent(self) -> None:
        self._show_page("Recent")

    def show_input(self) -> None:
        self._show_page("General")

    def open_issue(self) -> None:
        _, page = issue_action(self.state)
        if page:
            self._show_page(page)

    def _request_caption_width(self, width: int) -> None:
        padding = 2 * (int(self.content.cget("padx")) + int(self.content.cget("highlightthickness")))
        self.subtitle_view.canvas.configure(width=max(1, width - padding))

    def _bind_interactions_once(self) -> None:
        # A Toplevel bindtag naturally receives descendant events. Binding every
        # child as well would toggle twice (open, then immediately withdraw).
        self.root.bind("<ButtonPress-3>", self._begin_context_request)
        self.root.bind("<ButtonRelease-3>", self._on_context_request)
        self.root.bind("<Motion>", self._update_resize_cursor)
        self.root.bind("<Leave>", self._clear_resize_cursor)
        self.root.bind("<ButtonPress-1>", self._begin_pointer_action)
        self.root.bind("<B1-Motion>", self._pointer_drag)
        self.root.bind("<ButtonRelease-1>", self._end_pointer_action)
        self.root.bind("<Double-Button-1>", self._toggle_toolbar_event)
        for sequence, callback in (
            ("<Configure>", self._on_root_configure),
            ("<Map>", self._on_root_map),
            ("<Unmap>", self._on_root_unmap),
            ("<FocusIn>", self._on_root_focus),
            ("<FocusOut>", self._on_root_focus_out),
        ):
            bind_window_lifecycle(self.root, sequence, callback)
        self.root.bind("<Control-comma>", lambda _event: self._show_page("Appearance"))
        self.root.bind("<Control-f>", lambda _event: self._show_page("Recent", find=True))
        self.root.bind("<Control-slash>", lambda _event: self._show_page("Shortcuts"))
        self.root.bind("<Control-h>", lambda _event: self.toggle_toolbar())
        self.root.bind("<Control-q>", lambda _event: self.on_exit())
        self.root.bind("<Control-l>", lambda _event: self.on_clear())
        bind_start_stop(self.root, self._start_stop)
        bind_caption_commands(self.root, self.caption_action)
        self.root.bind("<Escape>", lambda _event: self.hide_settings_panel())
        self.root.bind("<F11>", lambda _event: self.toggle_borderless())
        bind_caption = getattr(self.subtitle_view, "set_pointer_handlers", None)
        if callable(bind_caption):
            bind_caption({
                "<ButtonPress-1>": self._begin_pointer_action,
                "<B1-Motion>": self._pointer_drag,
                "<ButtonRelease-1>": self._end_pointer_action,
                "<Double-Button-1>": self._toggle_toolbar_event,
                "<ButtonPress-3>": self._begin_context_request,
                "<ButtonRelease-3>": self._on_context_request,
                "<Motion>": self._update_resize_cursor,
                "<Leave>": self._clear_resize_cursor,
            })

    def _begin_context_request(self, _event: Any) -> None:
        # A deferred FocusOut may rearm recovery while the button is down.
        # Only the matching release should toggle the settings window.
        self._context_pressed = True
        self._suppress_focus_recovery()

    def _on_context_request(self, _event: Any) -> None:
        self._context_pressed = False
        # A fast click can finish before the previous FocusOut is dispatched.
        # Suppress that activation before its queued recovery reopens Settings.
        self.root.after_idle(self._suppress_focus_recovery)
        self.toggle_settings_panel()

    def _on_root_map(self, event: Any) -> None:
        if event.widget is self.root and not self.closing:
            if getattr(self, "_initial_fit_pending", False):
                self._initial_fit_pending = False
                self.root.after_idle(self._keep_in_workarea)
            self._focus_recovery_ready = True
            self.root.after_idle(self._sync_taskbar)
            self.root.after_idle(lambda: theme.native_chrome(self.root))
            self.root.after_idle(self._sync_caption_window)
            self.root.after_idle(self._recover_controls)

    def _on_root_unmap(self, event: Any) -> None:
        if event.widget is self.root:
            self._context_pressed = False
            self._sync_caption_window()

    def _on_root_focus(self, event: Any) -> None:
        if event.widget is self.root:
            self.root.after_idle(self._sync_caption_window)
            # A click can deliver FocusIn before ButtonPress. Let the pointer
            # handler distinguish a drag from an explicit taskbar activation.
            self.root.after_idle(self._recover_controls)

    def _on_root_focus_out(self, event: Any) -> None:
        if event.widget is self.root:
            self._focus_recovery_ready = True

    def _suppress_focus_recovery(self) -> None:
        # Let the pointer gesture decide what to show. Dismissing Settings
        # can also return focus directly to the invisible root.
        self._focus_recovery_ready = False

    def _sync_caption_window(self) -> None:
        self.windows.sync_caption()

    def _recover_controls(self) -> None:
        if (self.closing or self.windows.transition_pending or self._dragging or self._context_pressed
                or self._resize_session is not None or not self._focus_recovery_ready):
            return
        if self.state.opacity > 0 and self.state.toolbar_visible:
            return
        panel = self._existing_settings_panel()
        if panel is not None and panel.is_visible():
            return
        if panel is None:
            # A new Tk Toplevel can already report "normal" before show()
            # synchronizes the reader, window chrome and work area.
            panel = self._create_settings_panel()
        elif self.state.opacity == 0 and hasattr(panel, "select_page"):
            panel.select_page("Appearance")
        panel.show()

    def _sync_taskbar(self) -> None:
        self.windows.sync_taskbar()

    def reveal(self) -> None:
        """Handle an explicit request to show this instance on the Tk thread."""
        if self.closing:
            return
        self.windows.reveal()
        self._context_pressed = False
        self._focus_recovery_ready = True
        self._recover_controls()

    def _root_relative_pointer(self, event: Any) -> tuple[int, int]:
        root_x_getter = getattr(self.root, "winfo_rootx", self.root.winfo_x)
        root_y_getter = getattr(self.root, "winfo_rooty", self.root.winfo_y)
        return (
            int(event.x_root) - int(root_x_getter()),
            int(event.y_root) - int(root_y_getter()),
        )

    def _resize_direction_for_event(self, event: Any) -> str | None:
        if not self.state.borderless:
            return None
        pointer_x, pointer_y = self._root_relative_pointer(event)
        return resize_direction_at(
            pointer_x,
            pointer_y,
            width=int(self.root.winfo_width()),
            height=int(self.root.winfo_height()),
        )

    def _update_resize_cursor(self, event: Any) -> None:
        direction: str | None
        if self._resize_session is not None:
            direction = self._resize_session.direction
        else:
            direction = None if self._pointer_on_control(event) else self._resize_direction_for_event(event)
        self._set_resize_cursor(RESIZE_CURSORS.get(direction or "", ""))

    def _set_resize_cursor(self, cursor: str) -> None:
        self.root.configure(cursor=cursor)
        setter = getattr(self.subtitle_view, "set_cursor", None)
        if setter is not None:
            setter(cursor)

    def _clear_resize_cursor(self, _event: Any = None) -> None:
        if self._resize_session is None:
            self._set_resize_cursor("")

    def _begin_drag(self, event: Any) -> None:
        if self._resize_direction_for_event(event) is not None:
            self._dragging = False
            return
        self._dragging = True
        self._drag_origin = (int(event.x_root), int(event.y_root))
        self._drag_moved = False
        self.renderer.begin_drag(event)

    def _drag(self, event: Any) -> None:
        if not self._dragging or self._resize_session is not None:
            return
        origin = self._drag_origin
        if not self._drag_moved and origin is not None:
            if max(abs(int(event.x_root) - origin[0]), abs(int(event.y_root) - origin[1])) < 4:
                return
            self._drag_moved = True
        self.state.set_position("floating")
        self.renderer.drag(event)

    @staticmethod
    def _pointer_on_control(event: Any) -> bool:
        widget = getattr(event, "widget", None)
        widget_class = getattr(widget, "winfo_class", lambda: "")()
        return widget_class in {
            "Button", "TButton", "Scale", "TScale", "TCombobox", "Entry", "TEntry",
            "Checkbutton", "TCheckbutton", "Radiobutton", "TRadiobutton", "Scrollbar",
        }

    def _begin_pointer_action(self, event: Any) -> None:
        self._dragging = False
        self._drag_origin = None
        self._resize_session = None
        if self.closing or self._pointer_on_control(event):
            return
        self._suppress_focus_recovery()
        self.windows.activate_from_pointer()
        self._begin_resize(event)
        if self._resize_session is None:
            self._begin_drag(event)

    def _pointer_drag(self, event: Any) -> None:
        if self._resize_session is not None:
            self._resize_drag(event)
        else:
            self._drag(event)

    def _toggle_toolbar_event(self, event: Any) -> str | None:
        if self.closing or self._pointer_on_control(event) or self._resize_direction_for_event(event):
            return None
        self._dragging = False
        self._drag_origin = None
        self._resize_session = None
        self.toggle_toolbar()
        return "break"

    def _sync_toolbar(self) -> None:
        visible = self.state.toolbar_visible
        if visible == self._toolbar_packed:
            return
        if visible:
            self.control_bar.pack(fill="x", side="bottom", before=self.content)
        else:
            self.control_bar.pack_forget()
        self._toolbar_packed = visible
        self.root.after_idle(self._sync_caption_window)

    def toggle_toolbar(self) -> None:
        if self.closing:
            return
        self.state.toolbar_visible = not self.state.toolbar_visible
        self._sync_toolbar()
        self.render()

    def _begin_resize(self, event: Any) -> None:
        direction = self._resize_direction_for_event(event)
        if direction is None:
            return
        self._dragging = False
        self.state.set_position("floating")
        self._resize_session = ResizeSession(
            direction=direction,
            pointer_x=int(event.x_root),
            pointer_y=int(event.y_root),
            window_x=int(self.root.winfo_x()),
            window_y=int(self.root.winfo_y()),
            window_width=int(self.root.winfo_width()),
            window_height=int(self.root.winfo_height()),
        )
        self._set_resize_cursor(RESIZE_CURSORS[direction])

    def _resize_drag(self, event: Any) -> None:
        session = self._resize_session
        if session is None:
            return
        try:
            x, y, width, height = resized_geometry(
                x=session.window_x,
                y=session.window_y,
                width=session.window_width,
                height=session.window_height,
                direction=session.direction,
                delta_x=int(event.x_root) - session.pointer_x,
                delta_y=int(event.y_root) - session.pointer_y,
                minimum_width=self.minimum_width,
            )
            self.root.geometry(f"{width}x{height}+{x}+{y}")
        except (self.tk.TclError, ValueError):
            self._resize_session = None
            self._set_resize_cursor("")

    def _end_pointer_action(self, event: Any) -> None:
        self._dragging = False
        self._drag_origin = None
        self._resize_session = None
        self._update_resize_cursor(event)

    def _on_root_configure(self, event: Any) -> None:
        if getattr(event, "widget", self.root) is not self.root:
            return
        self._sync_caption_window()
        width = int(getattr(event, "width", self.root.winfo_width()))
        height = int(getattr(event, "height", self.root.winfo_height()))
        if width <= 1 or height <= 1:
            return
        current_size = (width, height)
        if current_size == self._last_root_size:
            return
        self._last_root_size = current_size
        if self.state.position != "floating":
            if height == self.root.winfo_reqheight():
                self.root.after_idle(self._keep_in_workarea)
            else:
                self.state.set_position("floating")

    def _start_stop(self) -> None:
        if self.state.stopping or self.closing:
            return
        if self.running:
            self.on_stop()
        else:
            self.on_start()

    def render(self) -> None:
        self.renderer.render(self.state)
        if self.renderer.stage is not None:
            self._sync_controls()
        panel = self._existing_settings_panel()
        if panel is not None and panel.is_visible():
            panel.sync()

    def _sync_controls(self) -> None:
        state, ui = self.state, self.ui
        tr = lambda text: translate(text, state.ui_language)
        ui.language(state.ui_language)
        assert self.renderer.stage is not None
        self.renderer.stage.update(state, demo=self.microphone_callbacks is None)
        action, _ = issue_action(state)
        if action:
            prominent = self.renderer.stage.shown
            symbol = ui.icon("forward", 15, theme.ACCENT) if prominent else ui.icon("alert", 16, theme.AMBER)
            self.issue_button.configure(text=tr(action), image=symbol, compound="right" if prominent else "left")
            if not self.issue_button.winfo_manager():
                self.issue_button.pack(side="bottom", before=self.subtitle_view.container, pady=(0, ui.px(5)))
        elif self.issue_button.winfo_manager():
            self.issue_button.pack_forget()
        self.clock.update(state)
        runtime = state.translation_runtime
        if runtime is None or not self.running or self.closing:
            self.runtime_button.pack_forget()
        else:
            text = "GPU" if runtime.accelerated else "CPU" if runtime.device == "cpu" else "…"
            style = ui.button_style("tinted" if runtime.accelerated else "quiet", theme.BAR, small=True)
            self.runtime_button.configure(text=text, style=style)
            if not self.runtime_button.winfo_manager():
                first = self.settings_button if self._compact_tools else self.recent_button
                self.runtime_button.pack(side="left", before=first, padx=(0, ui.px(4)))
        if state.preparing:
            self.status.configure(text=tr("Preparing..."), foreground=theme.AMBER)
        elif state.stopping:
            self.status.configure(text=tr("Stopping..."), foreground=theme.AMBER)
        elif state.listening and self.microphone_callbacks is None:
            self.status.configure(text=tr("Demo"), foreground=theme.ACCENT)
        elif action and not self.running:
            self.status.configure(text=tr("Needs attention"), foreground=theme.AMBER)
        if self.microphone_callbacks is not None:
            self._device_text = self._device_name()
            self._fit_device()
        self.pin_button.config(text=tr("Pinned" if state.topmost else "Unpinned"),
                               style=ui.button_style("tinted" if state.topmost else "tool", theme.BAR),
                               image=ui.icon("pin", 19, theme.ACCENT if state.topmost else theme.TEXT))
        self.settings_button.config(text=tr("Settings"))
        self.recent_button.config(text=tr("Recent captions"))
        self.more_button.config(text=tr("More"))
        theme.session_action(ui, self.start_stop_button, state, self.running, theme.BAR, closing=self.closing)
        self._status_text = self.status.cget("text")
        self._size_tools(self.control_bar.winfo_width())
        self.refresh_caption_controls()

    def set_running(self, running: bool, *, closing: bool = False) -> None:
        snapshot = (running, closing, self.state.status, self.state.preparing, self.state.stopping,
                    self.state.latest_error, self.state.srt_error, self.state.srt_path, self.state.ui_language,
                    self.state.translation_runtime)
        self.running = running
        self.closing = closing
        if snapshot == self._session_controls:
            self.renderer.render_captions(self.state)
            self.refresh_caption_controls()
            if self.settings_panel is not None:
                panel = self._existing_settings_panel()
                if self.state.settings_visible and panel is not None and panel.is_visible():
                    panel.refresh_reader()
        else:
            self._session_controls = snapshot
            self.render()

    def _create_settings_panel(self, initial_page: str = "Appearance") -> SettingsPanel:
        panel = SettingsPanel(
            self.root,
            self.state,
            on_start_stop=self._start_stop,
            on_clear=self.on_clear,
            on_toggle_russian=self.toggle_russian,
            on_toggle_topmost=self.toggle_topmost,
            on_toggle_borderless=self.toggle_borderless,
            on_position=self.set_position,
            on_opacity=self.set_opacity,
            on_chinese_font=self.set_chinese_font,
            on_russian_font=self.set_russian_font,
            on_exit=self.on_exit,
            is_running=lambda: self.running,
            microphone=self.microphone_callbacks,
            models=self.model_callbacks,
            on_open_subtitles=self.on_open_subtitles,
            on_text_opacity=self.set_text_opacity,
            on_toggle_outline=self.toggle_text_outline,
            on_color_change=self.render,
            on_language_change=self._change_language,
            on_toggle_toolbar=self.toggle_toolbar,
            on_hide=self._suppress_focus_recovery,
            on_restore_defaults=self.on_restore_defaults,
            on_open_logs=self.on_open_logs,
            on_dump_threads=self.on_dump_threads,
            initial_page=initial_page,
        )
        self.settings_panel = panel
        bind_caption_commands(panel.window, self.caption_action)
        return panel

    def _change_language(self) -> None:
        self.root.title(translate("Live Subtitles", self.state.ui_language))
        self.render()

    def _existing_settings_panel(self) -> SettingsPanel | None:
        panel = self.settings_panel
        if panel is None:
            return None
        if panel.exists():
            return panel
        self.settings_panel = None
        self.state.settings_visible = False
        return None

    def toggle_settings_panel(self) -> None:
        if self.closing or self.windows.transition_pending:
            return
        panel = self._existing_settings_panel()
        if panel is None:
            panel = self._create_settings_panel()
            panel.show()
            return
        if getattr(panel, "nav", None) is not None and panel.nav.active == "Recent":
            self._show_page("Appearance")
            return
        if panel.is_visible():
            panel.hide()
        else:
            panel.show()

    def hide_settings_panel(self) -> None:
        panel = self._existing_settings_panel()
        if panel is not None:
            panel.hide()
        else:
            self.state.settings_visible = False

    def close_popover(self) -> None:
        """Compatibility name used by the runtime; persistent panels are withdrawn."""

        self.hide_settings_panel()

    def toggle_russian(self) -> None:
        self.state.show_russian = not self.state.show_russian
        self.render()

    def toggle_topmost(self) -> None:
        self.state.topmost = not self.state.topmost
        self.windows.apply_topmost()
        self.render()

    def toggle_borderless(self) -> None:
        if self.closing or self.windows.transition_pending:
            return
        self._dragging = False
        self._resize_session = None
        self._set_resize_cursor("")
        self.state.borderless = not self.state.borderless
        self.windows.begin_decoration_change(self.render)

    def set_opacity(self, value: float) -> None:
        was_visible = self.state.opacity > 0
        self.state.opacity = min(1.0, max(0.0, float(value)))
        self.root.attributes("-alpha", float(self.state.opacity))
        self.subtitle_view.set_background_opacity(self.state.opacity)
        if self.renderer.stage is not None and was_visible != bool(self.state.opacity):
            self.render()
        if was_visible and not self.state.opacity:
            panel = self._existing_settings_panel()
            if panel is not None and panel.is_visible():
                # Mapping the hit surface can raise the overlay's native window group.
                panel.window.lift()

    def set_text_opacity(self, value: float) -> None:
        self.state.text_opacity = min(1.0, max(0.0, float(value)))
        self.render()

    def toggle_text_outline(self) -> None:
        self.state.text_outline = not self.state.text_outline
        self.render()

    def set_chinese_font(self, value: int) -> None:
        self.state.chinese_font_size = min(72, max(16, int(value)))
        self.render()

    def set_russian_font(self, value: int) -> None:
        self.state.russian_font_size = min(48, max(10, int(value)))
        self.render()

    def set_position(self, preset: str) -> None:
        self.state.set_position(preset)
        self._keep_in_workarea()

    def window_rectangle(self, *, for_preferences: bool = False) -> tuple[int, int, int, int]:
        height = self.root.winfo_height()
        # Zero stores a content-sized window so the next launch can fit its own rows.
        if for_preferences and height == self.root.winfo_reqheight():
            height = 0
        return (int(self.root.winfo_x()), int(self.root.winfo_y()),
                max(MIN_WINDOW_WIDTH, int(self.root.winfo_width())), int(height))

    def restore_geometry(self, rect: tuple[int, int, int, int]) -> None:
        self.state.set_position("floating")
        natural_height = rect[3] == 0
        if natural_height:
            self._request_caption_width(rect[2])
            self.root.geometry("")
            rect = (*rect[:3], self.root.winfo_reqheight())
        x, y, width, height = window_placement(
            self.root, self.root, rect, framed=not self.state.borderless
        )
        self._place_window((x, y, width, height), resize=not natural_height or (width, height) != rect[2:])

    def _place_window(self, rect: tuple[int, int, int, int], *, resize: bool = False) -> None:
        x, y, width, height = rect
        size = f"{width}x{height}" if resize else ""
        self.root.geometry(f"{size}+{x}+{y}")

    def _keep_in_workarea(self) -> None:
        if self.closing or self.windows.transition_pending:
            return
        rect = self.window_rectangle()
        fitted = window_placement(
            self.root, self.root, rect, framed=not self.state.borderless, preset=self.state.position
        )
        if fitted != rect:
            self._place_window(fitted, resize=fitted[2:] != rect[2:])
