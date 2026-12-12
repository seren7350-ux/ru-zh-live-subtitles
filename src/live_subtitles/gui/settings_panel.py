"""Settings window and its controller callbacks."""
from __future__ import annotations

from dataclasses import dataclass
from functools import partial
from typing import Any, Callable

from .. import __version__
from ..installed_assets import InstalledAssetsReport, display_path
from .i18n import LANGUAGES, LANGUAGE_NAMES, translate, translate_widgets
from .microphone_selector import MICROPHONE_FAILURE, MicrophoneSelectorSnapshot
from .workarea import window_placement
from .commands import bind_start_stop
from .state import DEFAULT_CHINESE_COLOR, SubtitleViewState
from . import settings_theme as theme
from .settings_controls import NumericScale, SwitchMotion
from .settings_pages import Navigation
from .recent import RecentCaptions
from .guidance import Tooltips
from . import artwork


@dataclass(frozen=True)
class MicrophonePanelCallbacks:
    """Callbacks that keep the settings panel independent of the controller."""

    refresh: Callable[[], MicrophoneSelectorSnapshot]
    select: Callable[[int | None], MicrophoneSelectorSnapshot]
    snapshot: Callable[[], MicrophoneSelectorSnapshot]
    can_change: Callable[[], bool]


@dataclass(frozen=True)
class ModelPanelCallbacks:
    """Callbacks for explicit, non-polling model setup actions."""

    recheck: Callable[[], InstalledAssetsReport]
    snapshot: Callable[[], InstalledAssetsReport]
    open_folder: Callable[[], None]
    open_instructions: Callable[[], None]


class SettingsPanel:
    """One persistent Toplevel that is hidden with withdraw, never destroyed to close."""

    def __init__(
        self,
        root: Any,
        state: SubtitleViewState,
        *,
        on_start_stop: Callable[[], None],
        on_clear: Callable[[], None],
        on_toggle_russian: Callable[[], None],
        on_toggle_topmost: Callable[[], None],
        on_toggle_borderless: Callable[[], None],
        on_position: Callable[[str], None],
        on_opacity: Callable[[float], None],
        on_chinese_font: Callable[[int], None],
        on_russian_font: Callable[[int], None],
        on_exit: Callable[[], None],
        is_running: Callable[[], bool],
        microphone: MicrophonePanelCallbacks | None = None,
        models: ModelPanelCallbacks | None = None,
        on_open_subtitles: Callable[[], None] | None = None,
        on_text_opacity: Callable[[float], None] | None = None,
        on_toggle_outline: Callable[[], None] | None = None,
        on_color_change: Callable[[], None] | None = None,
        on_toggle_toolbar: Callable[[], None] | None = None,
        on_hide: Callable[[], None] | None = None,
        on_restore_defaults: Callable[[str], None] | None = None,
        on_open_logs: Callable[[], None] | None = None,
        on_dump_threads: Callable[[], None] | None = None,
        on_language_change: Callable[[], None] | None = None,
        initial_page: str = "Appearance",
        tk_module: Any | None = None,
        ttk_module: Any | None = None,
    ) -> None:
        if tk_module is None:
            import tkinter
            tk_module = tkinter
        if ttk_module is None:
            from tkinter import ttk
            ttk_module = ttk
        assert tk_module is not None and ttk_module is not None
        self.tk, self.ttk, self.root = tk_module, ttk_module, root
        self.state_model = state
        self.on_start_stop, self.is_running = on_start_stop, is_running
        self.microphone, self.models = microphone, models
        self._on_hide, self._language_change = on_hide, on_language_change
        self._on_change = on_color_change or self.sync
        self._open_subtitles = on_open_subtitles
        self._language = ""
        self.last_geometry: str | None = None
        self.reader: RecentCaptions | None = None
        self._checks: dict[str, Any] = {}
        self._notice_timer = None
        self._dump_threads = on_dump_threads
        self._mic_signature: tuple | None = None
        self._picker_width = 0
        self._microphone_snapshot: MicrophoneSelectorSnapshot | None = None
        self._current_controls: tuple | None = None
        self.ui = ui = theme.install(ttk_module, root, tk_module)
        self.hints = Tooltips(ui, state)
        ui.language(state.ui_language)
        ui.fields()
        px = ui.px
        # A native transient owner would force the panel above the captions
        # even after the user clicks the captions. Keep only the Tk parent.
        self.window = window = tk_module.Toplevel(root, background=theme.SURFACE)
        window.attributes("-topmost", bool(state.topmost))
        window.attributes("-alpha", 1.0)
        self.nav = Navigation(window, root, ui, self.select_page)
        window.protocol("WM_DELETE_WINDOW", self.hide)
        window.bind("<Escape>", lambda _event: self.hide())
        window.bind("<Control-q>", lambda _event: on_exit())
        window.bind("<Control-l>", lambda _event: on_clear())
        window.bind("<Control-h>", lambda _event: on_toggle_toolbar() if on_toggle_toolbar else None)
        window.bind("<F11>", lambda _event: on_toggle_borderless())
        window.bind("<Control-comma>", lambda _e: self.nav.activate("Appearance"))
        window.bind("<Control-f>", lambda _e: self.find())
        window.bind("<Control-slash>", lambda _e: self.nav.activate("Shortcuts"))
        bind_start_stop(window, self.on_start_stop)
        self.pages = {name: page.body for name, page in self.nav.pages.items()}
        self.start_stop_button = ui.button(self.nav.bottom, "Start", on_start_stop, kind="primary",
                                           base=theme.SIDEBAR, glyph="play")
        self.start_stop_button.pack(side="bottom", fill="x")
        self.language_selector = ttk_module.Combobox(
            self.nav.bottom, values=LANGUAGE_NAMES, state="readonly",
            style="Language.TCombobox", font=ui.small, width=10, takefocus=True,
            exportselection=False)
        self.language_selector.pack(side="bottom", fill="x", pady=(0, px(10)))
        self.language_selector.current(LANGUAGES.index(state.ui_language))
        self.language_selector.bind("<<ComboboxSelected>>", self._change_language)
        self.language_selector.bind("<MouseWheel>", lambda _e: "break")
        self.hints.bind(self.language_selector, "Interface language")
        # Open the requested tool first. In particular a search must never
        # wait on PortAudio device enumeration or construct four sliders.
        self._pending_pages: dict[str, Callable[[], None]] = {
            "Appearance": partial(self._appearance, on_toggle_russian, on_chinese_font,
                                  on_russian_font, on_opacity, on_text_opacity, on_toggle_outline),
            "General": self._input,
            "More": partial(self._window_page, on_toggle_topmost, on_toggle_borderless,
                            on_toggle_toolbar, on_position),
            "Diagnostics": partial(self._diagnostics, on_clear, on_exit, on_open_logs),
            "Shortcuts": self._shortcuts,
        }
        self.input_reset_button = None
        if on_restore_defaults:
            for name in ("Appearance", "General", "More"):
                if name == "General" and not microphone:
                    continue
                button = ui.button(self.nav.pages[name].header, "Reset this page",
                                   partial(self._confirm_reset, name, on_restore_defaults),
                                   kind="quiet", small=True, glyph="refresh")
                button.pack(side="right")
                if name == "General":
                    self.input_reset_button = button
        self.select_page(initial_page)

    def tr(self, text):
        return translate(text, self.state_model.ui_language)

    def _label(self, parent, text, *, tone=theme.TEXT, base=theme.CARD, font=None, wrap=True,
               pady=(0, 0), pack=True, image=None):
        label = self.tk.Label(parent, text=self.tr(text), anchor="w", justify="left", font=font or self.ui.body,
                              background=base, foreground=tone, borderwidth=0, padx=0, pady=0,
                              image=image, compound="left")
        if wrap:
            # Use the actual available content width, including both insets.
            label.configure(wraplength=self.ui.px(400))
            def wrap(event):
                if event.width > self.ui.px(72) and int(label.cget("wraplength")) != event.width:
                    label.configure(wraplength=event.width)
            label.bind("<Configure>", wrap)
        if pack:
            label.pack(fill="x", pady=tuple(self.ui.px(v) for v in pady))
        return label

    def _section(self, parent, title, *, first=False):
        self._label(parent, title, base=theme.SURFACE, font=self.ui.font(13, True), tone=theme.MUTED,
                    pady=(0 if first else 19, 7))
        return self.ui.card(parent)

    def _row(self, parent, label="", *, pad=6, pack=True):
        row = self.tk.Frame(parent, background=theme.CARD, pady=self.ui.px(pad))
        if pack:
            row.pack(fill="x")
        if label:
            self._label(row, label, pack=False, wrap=False).pack(side="left")
        return row

    def _divider(self, parent):
        self.tk.Frame(parent, height=1, background=theme.LINE).pack(fill="x")

    def _button(self, parent, text, command, *, glyph="", kind="regular", side="left"):
        button = self.ui.button(parent, text, command, kind=kind, base=theme.CARD,
                                small=True, glyph=glyph)
        button.pack(side=side, padx=(0, self.ui.px(6)) if side == "left" else 0)
        return button

    def _check(self, parent, text, name, command):
        variable = self.tk.BooleanVar(self.window, value=bool(getattr(self.state_model, name)))
        self._checks[name] = variable
        row = self._row(parent, pad=5)
        motion = SwitchMotion(variable, command)
        check = self.ttk.Checkbutton(row, text=self.tr(text), variable=variable, command=motion.invoke,
                                     style="Live.TCheckbutton", takefocus=True)
        motion.control = check
        check.pack(side="right")
        label = self._label(row, text, pack=False)
        label.pack(side="left", fill="x", expand=True, padx=(0, self.ui.px(8)))
        label.bind("<ButtonRelease-1>", lambda _e: check.invoke())
        check.bind("<Return>", lambda _e: self.ui._invoke(check))
        return check

    def _scale(self, parent, label, unit, minimum, maximum, value, command):
        def changed(number):
            command(int(number))
            self._sync_visibility_note()
        control = NumericScale(parent, ui=self.ui, label=label, unit=unit, minimum=minimum,
                               maximum=maximum, value=value, command=changed)
        control.entry.bind("<MouseWheel>", self.nav._wheel)
        control.scale.bind("<MouseWheel>", self.nav._wheel)
        return control

    def _appearance(self, toggle_russian, chinese, russian, opacity, text_opacity, toggle_outline):
        state, parent = self.state_model, self.pages["Appearance"]
        self.visibility_note = self._label(parent, "", base=theme.SURFACE, tone=theme.AMBER,
                                           font=self.ui.small, pack=False)
        language = self._section(parent, "Language & size", first=True)
        self.chinese_scale = self._scale(language, "Chinese size", "pt", 16, 72,
                                         state.chinese_font_size, chinese)
        self._divider(language)
        self.russian_button = self._check(language, "Show Russian", "show_russian", toggle_russian)
        self.source_options = self.tk.Frame(language, background=theme.CARD)
        self._divider(self.source_options)
        self.russian_scale = self._scale(self.source_options, "Russian size", "pt", 10, 48,
                                         state.russian_font_size, russian)
        surface = self._section(parent, "Background & text")
        self.opacity_scale = self._scale(surface, "Background opacity", "%", 0, 100,
                                         state.opacity * 100, lambda v: opacity(v / 100))
        self._divider(surface)
        self.text_opacity_scale = self._scale(surface, "Text opacity", "%", 0, 100,
                                              state.text_opacity * 100,
                                              lambda v: text_opacity(v / 100) if text_opacity else None)
        self._divider(surface)
        self._swatches: list[tuple[Any, str | None]] = []
        self._colors(surface)
        self._divider(surface)
        self.outline_button = self._check(surface, "Text outline", "text_outline", toggle_outline or self.sync)
        self.outline_options = self.tk.Frame(surface, background=theme.CARD)
        self._divider(self.outline_options)
        self._check(self.outline_options, "Automatically choose outline color", "auto_outline_color",
                    self._set_auto_outline)
        self.manual_options = self.tk.Frame(self.outline_options, background=theme.CARD)
        self._divider(self.manual_options)
        row = self._row(self.manual_options, "Manual outline color")
        self.outline_color = self._button(row, "", partial(self._choose_color, "Manual outline color",
                                                           "outline_color"), side="right")

    def _colors(self, parent):
        row = self._row(parent, pad=6)
        label = self._label(row, "Text color", pack=False, wrap=False)
        label.pack(side="left")
        palette = self.tk.Frame(row, background=theme.CARD)
        palette.pack(side="right")
        for color, name in ((None, "Default color"), ("#ffffff", "White"), ("#ffdf75", "Yellow"),
                            ("#99f2ca", "Mint"), ("#96d7ff", "Sky blue"), ("#ffb5c7", "Pink")):
            button = self.ui.button(palette, name, partial(self._set_color, color), kind="swatch",
                                    icon_only=True, base=theme.CARD, image=self._swatch(color, False))
            button.pack(side="left", padx=self.ui.px(1))
            self.hints.bind(button)
            self._swatches.append((button, color))
        self.custom = self.ui.button(palette, "Custom color", partial(self._choose_color, "Text color",
                                     "text_color"), glyph="more", kind="tool", base=theme.CARD,
                                     icon_only=True, small=True)
        self.custom.pack(side="left")
        self.hints.bind(self.custom)
        def fit(_event):
            stacked = label.winfo_reqwidth() + palette.winfo_reqwidth() + self.ui.px(6) > row.winfo_width()
            label.pack_configure(side="top" if stacked else "left", anchor="w" if stacked else "center")
            palette.pack_configure(side="top" if stacked else "right", anchor="e")
        row.bind("<Configure>", fit)
        label.bind("<Configure>", fit)
        self._custom_image = None
        self._outline_image = None

    def _swatch(self, color, selected):
        return self.ui.image(artwork.swatch, self.ui.px(26), color or "", selected)

    def _set_color(self, color):
        self.state_model.text_color = color
        self._on_change()

    def _choose_color(self, label, name):
        from tkinter.colorchooser import askcolor
        current = getattr(self.state_model, name) or DEFAULT_CHINESE_COLOR
        _, color = askcolor(color=current, parent=self.window, title=self.tr(label))
        if color:
            setattr(self.state_model, name, color.lower())
            self._on_change()

    def _update_colors(self):
        state = self.state_model
        for button, color in self._swatches:
            button.configure(image=self._swatch(color, state.text_color == color))
        custom = state.text_color and all(state.text_color != c for _, c in self._swatches)
        # User-picked colors must not accumulate in the shared image cache.
        def chip(color, selected):
            return self.tk.PhotoImage(master=self.window, format="png",
                                      data=artwork.swatch(self.ui.px(24), color, selected))
        self._custom_image = chip(state.text_color, True) if custom else self.ui.icon("more", 16)
        self.custom.configure(image=self._custom_image)
        self._outline_image = chip(state.outline_color, False)
        self.outline_color.configure(text=state.outline_color.upper(), image=self._outline_image, compound="left")

    def _set_auto_outline(self):
        self.state_model.auto_outline_color = self._checks["auto_outline_color"].get()
        self._on_change()

    def _set_auto_start(self):
        self.state_model.auto_start = bool(self._checks["auto_start"].get())

    def _input(self):
        ui, px = self.ui, self.ui.px
        parent = self.pages["General"]
        self.microphone_combobox: Any | None = None
        self.microphone_refresh_button: Any | None = None
        self.microphone_status: Any | None = None
        if self.microphone:
            audio = self._section(parent, "Microphone input", first=True)
            row = self._row(audio)
            self.microphone_refresh_button = self._button(
                row, "Refresh", self._refresh_microphones, glyph="refresh", side="right")
            self.microphone_combobox = self.ttk.Combobox(
                row, state="readonly", style="Live.TCombobox", font=ui.body,
                takefocus=True, width=10, exportselection=False)
            self.microphone_combobox.pack(side="left", fill="x", expand=True, padx=(0, px(10)))
            self.microphone_combobox.bind("<<ComboboxSelected>>", self._on_microphone_selected)
            self.microphone_combobox.bind("<Configure>", self._resize_picker)
            self.microphone_combobox.bind("<MouseWheel>", self.nav._wheel)
            self.microphone_status = self._label(audio, "", tone=theme.MUTED, font=ui.small, pady=(2, 8))
            # Device enumeration is explicit. Never poll PortAudio on updates.
            self._refresh_microphones(initial=True)
        session = self._section(parent, "Session", first=not self.microphone)
        self.progress_status = self._label(session, "", font=ui.strong, pady=(8, 4))
        self.input_error = self._label(session, "", tone=theme.ERROR, font=ui.small, pack=False)
        self.input_model_status = self._label(session, "", tone=theme.MUTED, font=ui.small, pady=(0, 8))
        self.input_model_help = None
        if self.models:
            self.input_model_help = ui.button(session, "Model setup help", self.models.open_instructions,
                                              kind="link", base=theme.CARD, small=True)
            self._divider(session)
            self._check(session, "Start automatically", "auto_start", self._set_auto_start)
        if self.microphone:
            self._label(parent, "F8 to start or stop. Audio is processed on this computer.",
                        base=theme.SURFACE, tone=theme.MUTED, font=ui.small, pady=(14, 0))

    def _window_page(self, topmost, borderless, toolbar, position):
        parent = self.pages["More"]
        behavior = self._section(parent, "Window behavior", first=True)
        self.pin_button = self._check(behavior, "Always on top", "topmost", topmost)
        self._divider(behavior)
        self.border_button = self._check(behavior, "Borderless window", "borderless", borderless)
        self._divider(behavior)
        self.toolbar_button = self._check(behavior, "Show toolbar", "toolbar_visible", toolbar or self.sync)
        self._divider(behavior)
        row = self._row(behavior)
        for preset, icon in (("top", "up"), ("bottom", "down")):
            self.ui.button(row, f"Move to {preset}", partial(position, preset),
                           small=True, glyph=icon, base=theme.CARD).pack(
                side="left", fill="x", expand=True, padx=(0, self.ui.px(4)))
        self.subtitles_button: Any | None = None
        self.subtitles_status: Any | None = None
        if self._open_subtitles:
            files = self._section(parent, "Subtitle files")
            self.subtitles_status = self._label(files, "", pady=(7, 3))
            self._label(files, "Russian originals are saved in the russian subfolder.", font=self.ui.small,
                        tone=theme.MUTED, pady=(0, 6))
            self.subtitles_button = self._button(self._row(files), "Open subtitles folder",
                                                 self._open_subtitles, glyph="folder")

    def _diagnostics(self, clear, exit_app, logs):
        parent = self.pages["Diagnostics"]
        self.model_status: Any | None = None
        self.model_recheck_button: Any | None = None
        self.diagnostics_error = self._label(parent, "", base=theme.SURFACE, tone=theme.ERROR,
                                             font=self.ui.small, pack=False)
        self.model_heading = self._label(parent, "Model assets" if self.models else "Session",
                                         font=self.ui.font(13, True), tone=theme.MUTED,
                                         base=theme.SURFACE, pady=(0, 7))
        models = self.ui.card(parent)
        if self.models:
            self.model_status = self._label(models, "", pady=(7, 3))
            self.model_recheck_button = self._button(self._row(models), "Recheck model assets",
                                                      self._recheck_models, glyph="refresh")
            self._divider(models)
            self._button(self._row(models, pad=4), "Open model folder", self.models.open_folder,
                         kind="link", glyph="folder")
            self._button(self._row(models, pad=3), "Open model setup instructions",
                         self.models.open_instructions, kind="link")
        else:
            self._label(models, "Demo mode · no microphone or models required.", pady=(8, 8))
        if logs or self._dump_threads:
            support = self._section(parent, "Troubleshooting")
            if logs:
                self._button(self._row(support, pad=4), "Open logs folder", logs, glyph="folder")
            if self._dump_threads:
                self._button(self._row(support, pad=4), "Save thread diagnostics", self._save_diagnostics)
        self.notice = self._label(parent, "", base=theme.SURFACE, tone=theme.GREEN,
                                  font=self.ui.small, pack=False)
        self.about = self._label(parent, f"Russian–Chinese Live Subtitles  {__version__}",
                                 base=theme.SURFACE, tone=theme.MUTED, font=self.ui.small, pady=(18, 9))
        # Keep recovery actions accessible when the entire overlay is transparent.
        row = self.tk.Frame(parent, background=theme.SURFACE)
        row.pack(fill="x")
        for text, action in (("Clear display", clear), ("Exit application", exit_app)):
            self.ui.button(row, text, action, kind="quiet", small=True).pack(side="left")

    def _save_diagnostics(self):
        if self._dump_threads:
            self._dump_threads()
            self._feedback("Diagnostics saved to the logs folder.")

    def _feedback(self, text):
        if self._notice_timer is not None:
            self.window.after_cancel(self._notice_timer)
        self.notice.configure(text=self.tr(text))
        self.notice.pack(fill="x", pady=(self.ui.px(10), 0), before=self.about)
        def hide():
            self._notice_timer = None
            self.notice.pack_forget()
        self._notice_timer = self.window.after(3000, hide)

    def _shortcuts(self):
        parent = self.pages["Shortcuts"]
        self._label(parent, "Shortcuts work while either window is active.", font=self.ui.small,
                    base=theme.SURFACE, tone=theme.MUTED, pady=(0, 13))
        for group in (
            (("Start or stop", "F8"), ("Find in recent captions", "Ctrl + F"),
             ("Clear display", "Ctrl + L"), ("Exit application", "Ctrl + Q")),
            (("Settings", "Ctrl + ,"), ("Toggle toolbar", "Ctrl + H"),
             ("Borderless window", "F11"), ("Shortcuts", "Ctrl + /"),
             ("Switch pages", "Ctrl + 1–6"), ("Close settings", "Esc")),
        ):
            card = self.ui.card(parent, pady=(0, self.ui.px(13)))
            for index, (text, key) in enumerate(group):
                if index:
                    self._divider(card)
                row = self._row(card, pad=7)
                self._label(row, key, font=self.ui.font(13, True), tone=theme.ACCENT,
                            pack=False, wrap=False).pack(side="right", padx=(self.ui.px(8), 0))
                self._label(row, text)
        self._label(parent, "Drag to move. Double-click to toggle controls. Right-click for settings.",
                    font=self.ui.small, tone=theme.MUTED, base=theme.SURFACE)

    def select_page(self, name):
        if name == self.nav.active:
            return "break"
        if self.nav.active == "Recent" and name != "Recent" and self.reader:
            self.reader.clear()
        if name in self._pending_pages:
            self._pending_pages[name]()
            del self._pending_pages[name]
        self.nav.select(name)
        self._update_title()
        if name == "Recent":
            if self.reader is None:
                page = self.nav.pages[name]
                self.reader = RecentCaptions(page, self.ui, self.state_model, self._open_subtitles)
            self.reader.refresh()
        self.sync()
        return "break"

    def _update_title(self):
        section = "Recent captions" if self.nav.active == "Recent" else "Settings"
        self.window.title(f"{self.tr(section)} · {self.tr('Live Subtitles')}")

    def find(self):
        self.select_page("Recent")
        assert self.reader is not None
        self.window.after_idle(self.reader.focus)
        return "break"

    def refresh_reader(self):
        if self.reader is not None and self.nav.active == "Recent" and self.state_model.settings_visible:
            self.reader.refresh()

    def _confirm_reset(self, page: str, callback: Callable[[str], None]) -> None:
        from tkinter import messagebox
        if page == "General" and not self._can_change_microphone():
            return
        language = self.state_model.ui_language
        if messagebox.askyesno(
            translate("Reset this page", language),
            translate("Reset only this page? Interface language and other pages are kept.", language),
            parent=self.window, default="no",
        ):
            callback(page)

    def _change_language(self, _event=None) -> None:
        index = self.language_selector.current()
        if 0 <= index < len(LANGUAGES):
            self.state_model.ui_language = LANGUAGES[index]
            self.sync()
            if self._language_change:
                self._language_change()

    def _refresh_microphones(self, *, initial: bool = False) -> None:
        if self.microphone is None:
            return
        if not initial and not self._can_change_microphone():
            self.sync()
            return
        self._microphone_snapshot = self.microphone.refresh()
        self._sync_microphone_controls()
        if not initial:
            self._on_change()

    def _on_microphone_selected(self, _event: Any = None) -> None:
        if (
            self.microphone is None
            or self.microphone_combobox is None
            or not self._can_change_microphone()
        ):
            self.sync()
            return
        position = int(self.microphone_combobox.current())
        snapshot = self._microphone_snapshot or self.microphone.snapshot()
        if not 0 <= position < len(snapshot.choices):
            return
        choice = snapshot.choices[position]
        if choice.available:
            self._microphone_snapshot = self.microphone.select(choice.device_index)
        else:
            self.microphone_combobox.current(snapshot.selected_position)
        self._sync_microphone_controls()
        if choice.available:
            self._on_change()

    def _can_change_microphone(self) -> bool:
        return bool(
            self.microphone is not None
            and self.microphone.can_change()
            and not self.is_running()
            and not self.state_model.preparing
            and not self.state_model.stopping
        )

    def _resize_picker(self, event):
        width = max(self.ui.px(75), (event.width - self.ui.px(42)) // 12 * 12)
        if self._picker_width != width:
            self._picker_width = width
            self._fit_choices()

    def _fit_choices(self):
        snapshot = self._microphone_snapshot
        if snapshot and self.microphone_combobox is not None:
            labels = (c.menu_label(self.state_model.ui_language) for c in snapshot.choices)
            values = tuple(theme.fit_label(self.ui.body, label, self._picker_width) for label in labels)
            self.microphone_combobox.config(values=values)
            self.microphone_combobox.current(snapshot.selected_position)

    def _sync_microphone_controls(self) -> None:
        if (
            self.microphone is None
            or self.microphone_combobox is None
            or self.microphone_refresh_button is None
            or self.microphone_status is None
        ):
            return
        snapshot = self.microphone.snapshot()
        self._microphone_snapshot = snapshot
        can_change = self._can_change_microphone()
        signature = snapshot, can_change, self.state_model.ui_language
        if self._mic_signature == signature:
            return
        self._mic_signature = signature
        self.microphone_combobox.config(state="readonly" if can_change else "disabled")
        self._fit_choices()
        self.microphone_refresh_button.config(state="normal" if can_change else "disabled")
        status = (snapshot.detail(self.state_model.ui_language) if can_change
                  else self.tr("Stop subtitles before changing the microphone."))
        self.microphone_status.config(text=status, foreground=theme.AMBER if can_change and snapshot.problem
                                      else theme.MUTED)

    def _recheck_models(self) -> None:
        if self.models is not None:
            report = self.models.recheck()
            self._sync_model_controls()
            if report.ready:
                self._feedback("Model check complete.")

    def _sync_model_controls(self) -> None:
        has_input = "General" not in self._pending_pages
        has_details = "Diagnostics" not in self._pending_pages
        if not (has_input or has_details):
            return
        if self.models is None:
            if has_input:
                self.input_model_status.configure(text=self.tr("Demo mode · no microphone or models required."))
            return
        report = self.models.snapshot()
        if has_details and self.model_status is not None:
            if report.ready:
                status = self.tr("Models ready for offline use.")
            else:
                missing = ", ".join(item.model_id for item in report.missing_models)
                status = (f"{self.tr('Model setup required')} · {missing}\n"
                          f"{display_path(report.model_root)}")
            self.model_status.config(text=status, foreground=theme.GREEN if report.ready else theme.ERROR)
        if not has_input:
            return
        ready = "Offline model files found." if self.state_model.preparing else "Models ready for offline use."
        self.input_model_status.configure(
            text=self.tr(ready if report.ready else "Model files need attention before starting."),
            foreground=theme.MUTED if report.ready else theme.ERROR)
        if self.input_model_help is not None:
            self._display(self.input_model_help, not report.ready, anchor="w", pady=self.ui.px(5),
                          after=self.input_model_status)

    @staticmethod
    def _display(widget, visible, **options):
        if visible and not widget.winfo_manager():
            widget.pack(**options)
        elif not visible and widget.winfo_manager():
            widget.pack_forget()

    def _sync_visibility_note(self):
        state = self.state_model
        hidden = state.opacity == 0 or state.text_opacity == 0
        text = ("Background and text are hidden. Settings stay available." if state.opacity == state.text_opacity == 0
                else "Text is hidden. Increase text opacity to see captions." if state.text_opacity == 0
                else "Background and controls are hidden. Right-click the captions for settings.")
        self.visibility_note.configure(text=self.tr(text) if hidden else "")
        # Adding the warning above the slider would move it under the pointer.
        self._display(self.visibility_note, hidden, fill="x", pady=(self.ui.px(8), 0))

    def exists(self) -> bool:
        try:
            return bool(self.window.winfo_exists())
        except self.tk.TclError:
            return False

    def is_visible(self) -> bool:
        if not self.exists():
            return False
        try:
            return str(self.window.state()) != "withdrawn"
        except self.tk.TclError:
            return False

    def sync(self) -> None:
        if not self.exists():
            return
        state = self.state_model
        running = self.is_running()
        localized = self._language != state.ui_language
        if localized:
            previous_language = self._language
            self._language = state.ui_language
            self.ui.language(self._language)
            self._update_title()
            self.language_selector.current(LANGUAGES.index(self._language))
            if previous_language:
                translate_widgets(self.window, self._language)
            if self.reader and self.nav.active == "Recent":
                self.reader.localize(keep_tail=True)
        for name, variable in self._checks.items():
            if variable.get() != bool(getattr(state, name)):
                variable.set(bool(getattr(state, name)))
        if "Appearance" not in self._pending_pages:
            self._sync_appearance(localized)
        if "General" not in self._pending_pages:
            self._sync_input()
        if "Diagnostics" not in self._pending_pages:
            self._sync_diagnostics()
        if "More" not in self._pending_pages and self.subtitles_status is not None:
            text = state.srt_error or ("Subtitles are saved automatically (SRT)." if state.srt_path
                                       else "SRT recording starts with the next session.")
            self.subtitles_status.config(text=self.tr(text), foreground=theme.ERROR if state.srt_error else theme.TEXT)
        theme.session_action(self.ui, self.start_stop_button, state, running, theme.SIDEBAR)
        self._sync_model_controls()
        self.refresh_reader()

    def _sync_appearance(self, localized):
        state = self.state_model
        self._sync_visibility_note()
        self._display(self.source_options, state.show_russian, fill="x")
        self._display(self.outline_options, state.text_outline, fill="x")
        self._display(self.manual_options, not state.auto_outline_color, fill="x")
        colors = (state.text_color, state.outline_color)
        if self._current_controls != colors:
            self._update_colors()
            self._current_controls = colors
        for scale, value in ((self.opacity_scale, state.opacity * 100),
                             (self.text_opacity_scale, state.text_opacity * 100),
                             (self.chinese_scale, state.chinese_font_size),
                             (self.russian_scale, state.russian_font_size)):
            if scale.value != round(value):
                scale.sync(value)
            if localized and hasattr(scale.label, "winfo_reqwidth"):
                self.window.after_idle(scale.layout)

    def _sync_input(self):
        state = self.state_model
        self._sync_microphone_controls()
        mic = self._microphone_snapshot
        input_failure = state.latest_error.startswith(MICROPHONE_FAILURE)
        repeated = mic is not None and input_failure and state.latest_error == MICROPHONE_FAILURE + mic.status
        blocked = state.status == "Ready" and (input_failure or (mic and mic.problem))
        status = ("Could not start" if input_failure else "Needs attention") if blocked else state.status
        self.progress_status.configure(text=self.tr(status), foreground=theme.AMBER if blocked else
                                       theme.GREEN if state.listening else theme.TEXT)
        missing = state.latest_error.startswith("Model setup required:")
        self.input_error.configure(text=self.tr(state.latest_error) if not missing and not repeated else "")
        self._display(self.input_error, bool(state.latest_error and not missing and not repeated), fill="x",
                      pady=(0, self.ui.px(6)), after=self.progress_status)
        if self.input_reset_button is not None:
            self.input_reset_button.configure(
                state="normal" if self._can_change_microphone() else "disabled")

    def _sync_diagnostics(self):
        state = self.state_model
        missing = state.latest_error.startswith("Model setup required:")
        self.diagnostics_error.configure(text=self.tr("Reinstall the missing files and check again." if missing
                                                       else state.latest_error or state.srt_error))
        self._display(self.diagnostics_error, bool(state.latest_error or state.srt_error),
                      fill="x", pady=(0, self.ui.px(10)), before=self.model_heading)

    def show(self) -> None:
        if not self.exists():
            raise self.tk.TclError("settings panel no longer exists")
        self.window.deiconify()
        if self.last_geometry and not self.state_model.settings_visible:
            self.window.geometry(self.last_geometry)
        self.sync()
        self.window.attributes("-alpha", 1.0)
        self.window.attributes("-topmost", bool(self.state_model.topmost))
        self.window.lift()
        self.state_model.settings_visible = True
        self.window.after_idle(lambda: theme.native_chrome(self.window))
        self.refresh_reader()
        self.window.after_idle(self._fit_into_workarea)
        # geometry()/deiconify() are asynchronous WM requests. The idle pass
        # can still see the old position, before the saved geometry is applied.
        # Recheck once after mapping settles; never clamp while the user drags.
        self.window.after(100, self._fit_into_workarea)

    def _fit_into_workarea(self) -> None:
        if not self.exists() or not self.is_visible():
            return
        window = self.window
        rect = (window.winfo_x(), window.winfo_y(), window.winfo_width(), window.winfo_height())
        fitted = window_placement(window, self.root, rect, framed=True)
        if fitted != rect:
            x, y, width, height = fitted
            window.geometry(f"{width}x{height}+{x}+{y}")

    def hide(self) -> None:
        if not self.exists():
            self.state_model.settings_visible = False
            return
        try:
            if self._on_hide is not None:
                self._on_hide()
            if self.reader:
                self.reader.clear()
            self.hints.dismiss()
            self.last_geometry = str(self.window.geometry())
            self.window.withdraw()
        finally:
            self.state_model.settings_visible = False
