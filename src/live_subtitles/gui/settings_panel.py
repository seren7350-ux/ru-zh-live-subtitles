"""Settings window and its controller callbacks."""
from __future__ import annotations

from dataclasses import dataclass, replace
from functools import partial
import sys
from typing import Any, Callable

from ..installed_assets import InstalledAssetsReport
from .i18n import LANGUAGES, LANGUAGE_NAMES, translate, translate_widgets
from .microphone_selector import MICROPHONE_FAILURE, MicrophoneSelectorSnapshot
from .workarea import window_placement
from .windows_taskbar import bind_window_lifecycle, create_settings_window
from .commands import bind_start_stop
from .state import DEFAULT_CHINESE_COLOR, SubtitleViewState
from . import settings_theme as theme
from .settings_controls import NumericScale, SwitchMotion
from .settings_pages import Navigation
from .settings_form import SettingsForm
from .diagnostics_page import DiagnosticsPage, model_status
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

    recheck: Callable[[], None]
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
        on_dump_threads: Callable[[], bool] | None = None,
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
        self._checks: dict[str, Any] = {}
        self.diagnostics: DiagnosticsPage | None = None
        self._mic_signature: tuple | None = None
        self._picker_width = 0
        self._microphone_snapshot: MicrophoneSelectorSnapshot | None = None
        self._current_controls: tuple | None = None
        self.ui = ui = theme.install(ttk_module, root, tk_module)
        self.form = SettingsForm(ui)
        self.hints = Tooltips(ui, state)
        ui.language(state.ui_language)
        ui.fields()
        px = ui.px
        self.minimized = False
        if sys.platform == "win32" and hasattr(root, "tk"):
            window = create_settings_window(root, tk_module, theme.SURFACE)
        else:
            window = tk_module.Toplevel(root, background=theme.SURFACE)
        self.window = window
        self._timers: set[str] = set()
        window.bind("<Destroy>", self._dispose)
        if sys.platform == "win32":
            bind_window_lifecycle(window, "<Unmap>", self._on_unmap)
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
        # Build only the requested page. Enumerate devices on demand.
        self._pending_pages: dict[str, Callable[[], None]] = {
            "Appearance": partial(self._appearance, on_toggle_russian, on_chinese_font,
                                  on_russian_font, on_opacity, on_text_opacity, on_toggle_outline),
            "General": self._input,
            "More": partial(self._window_page, on_toggle_topmost, on_toggle_borderless,
                            on_toggle_toolbar, on_position),
            "Diagnostics": partial(self._diagnostics, on_clear, on_exit, on_open_logs, on_dump_threads),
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

    def _checked(self, name: str) -> bool:
        state = self.state_model
        if name == "double":
            return state.captions.layout == "double"
        if name in ("smart_segments", "pretranslate"):
            return getattr(state.captions, name)
        return bool(getattr(state, name))

    def _set_caption(self, name: str) -> None:
        state = self.state_model
        checked = self._checks[name].get()
        if name == "double":
            state.captions = replace(state.captions, layout="double" if checked else "single")
        elif name == "smart_segments":
            state.captions = replace(state.captions, smart_segments=checked)
        elif name == "pretranslate":
            state.captions = replace(state.captions, pretranslate=checked)
        self._on_change()

    def _check(self, parent, text, name, command):
        variable = self.tk.BooleanVar(self.window, value=self._checked(name))
        self._checks[name] = variable
        row = self.form.row(parent, pad=5)
        motion = SwitchMotion(variable, command)
        check = self.ttk.Checkbutton(row, text=self.tr(text), variable=variable, command=motion.invoke,
                                     style="Live.TCheckbutton", takefocus=True)
        motion.attach(check)
        check.pack(side="right")
        label = self.form.label(row, text, pack=False)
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
        self.visibility_note = self.form.label(parent, "", base=theme.SURFACE, tone=theme.AMBER,
                                           font=self.ui.small, pack=False)
        language = self.form.section(parent, "Language & size", first=True)
        self.chinese_scale = self._scale(language, "Chinese size", "pt", 16, 72,
                                         state.chinese_font_size, chinese)
        self.form.divider(language)
        self.layout_button = self._check(language, "Allow two Chinese lines", "double",
                                         partial(self._set_caption, "double"))
        self.form.divider(language)
        self.russian_button = self._check(language, "Show Russian", "show_russian", toggle_russian)
        self.source_options = self.tk.Frame(language, background=theme.CARD)
        self.form.divider(self.source_options)
        self.russian_scale = self._scale(self.source_options, "Russian size", "pt", 10, 48,
                                         state.russian_font_size, russian)
        surface = self.form.section(parent, "Background & text")
        self.opacity_scale = self._scale(surface, "Background opacity", "%", 0, 100,
                                         state.opacity * 100, lambda v: opacity(v / 100))
        self.form.divider(surface)
        self.text_opacity_scale = self._scale(surface, "Text opacity", "%", 0, 100,
                                              state.text_opacity * 100,
                                              lambda v: text_opacity(v / 100) if text_opacity else None)
        self.form.divider(surface)
        self._swatches: list[tuple[Any, str | None]] = []
        self._colors(surface)
        self.form.divider(surface)
        self.outline_button = self._check(surface, "Text outline", "text_outline", toggle_outline or self.sync)
        self.outline_options = self.tk.Frame(surface, background=theme.CARD)
        self.form.divider(self.outline_options)
        self._check(self.outline_options, "Automatically choose outline color", "auto_outline_color",
                    self._set_auto_outline)
        self.manual_options = self.tk.Frame(self.outline_options, background=theme.CARD)
        self.form.divider(self.manual_options)
        row = self.form.row(self.manual_options, "Manual outline color")
        self.outline_color = self.form.button(row, "", partial(self._choose_color, "Manual outline color",
                                                           "outline_color"), side="right")

    def _colors(self, parent):
        row = self.form.row(parent, pad=6)
        label = self.form.label(row, "Text color", pack=False, wrap=False)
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
        from ..fault_diagnostics import pause_gui_watchdog
        current = getattr(self.state_model, name) or DEFAULT_CHINESE_COLOR
        with pause_gui_watchdog():
            _, color = askcolor(color=current, parent=self.window, title=self.tr(label))
        if color and self.exists():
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
            audio = self.form.section(parent, "Microphone input", first=True)
            row = self.form.row(audio)
            self.microphone_refresh_button = self.form.button(
                row, "Refresh", self._refresh_microphones, glyph="refresh", side="right")
            self.microphone_combobox = self.ttk.Combobox(
                row, state="readonly", style="Live.TCombobox", font=ui.body,
                takefocus=True, width=10, exportselection=False)
            self.microphone_combobox.pack(side="left", fill="x", expand=True, padx=(0, px(10)))
            self.microphone_combobox.bind("<<ComboboxSelected>>", self._on_microphone_selected)
            self.microphone_combobox.bind("<Configure>", self._resize_picker)
            self.microphone_combobox.bind("<MouseWheel>", self.nav._wheel)
            self.microphone_status = self.form.label(audio, "", tone=theme.MUTED, font=ui.small, pady=(2, 8))
            # Device enumeration is explicit. Never poll PortAudio on updates.
            self._refresh_microphones(initial=True)
        session = self.form.section(parent, "Session", first=not self.microphone)
        self.progress_status = self.form.label(session, "", font=ui.strong, pady=(8, 4))
        self.input_error = self.form.label(session, "", tone=theme.ERROR, font=ui.small, pack=False)
        self.input_model_status = self.form.label(session, "", tone=theme.MUTED, font=ui.small, pady=(0, 8))
        self.input_model_help = None
        if self.models:
            self.input_model_help = ui.button(session, "Model setup help", self.models.open_instructions,
                                              kind="link", base=theme.CARD, small=True)
            self.form.divider(session)
            self._check(session, "Start automatically", "auto_start", self._set_auto_start)
            engine = self.form.section(parent, "Recognition and translation")
            self.segment_button = self._check(engine, "Smart segmentation", "smart_segments",
                                               partial(self._set_caption, "smart_segments"))
            self.form.divider(engine)
            self.pretranslate_button = self._check(engine, "Prepare translation early", "pretranslate",
                                                    partial(self._set_caption, "pretranslate"))
            self.form.label(engine, "These two options apply the next time you start listening.",
                            tone=theme.MUTED, font=ui.small, pady=(2, 8))
        if self.microphone:
            self.form.label(parent, "F8 to start or stop. Audio is processed on this computer.",
                        base=theme.SURFACE, tone=theme.MUTED, font=ui.small, pady=(14, 0))

    def _window_page(self, topmost, borderless, toolbar, position):
        parent = self.pages["More"]
        behavior = self.form.section(parent, "Window behavior", first=True)
        self.pin_button = self._check(behavior, "Always on top", "topmost", topmost)
        self.form.divider(behavior)
        self.border_button = self._check(behavior, "Borderless window", "borderless", borderless)
        self.form.divider(behavior)
        self.toolbar_button = self._check(behavior, "Show toolbar", "toolbar_visible", toolbar or self.sync)
        self.form.divider(behavior)
        row = self.form.row(behavior)
        for preset, icon in (("top", "up"), ("bottom", "down")):
            self.ui.button(row, f"Move to {preset}", partial(position, preset),
                           small=True, glyph=icon, base=theme.CARD).pack(
                side="left", fill="x", expand=True, padx=(0, self.ui.px(4)))
        self.subtitles_button: Any | None = None
        self.subtitles_status: Any | None = None
        if self._open_subtitles:
            files = self.form.section(parent, "Subtitle files")
            self.subtitles_status = self.form.label(files, "", pady=(7, 3))
            self.form.label(files, "Russian originals are saved in the russian subfolder.", font=self.ui.small,
                        tone=theme.MUTED, pady=(0, 6))
            self.subtitles_button = self.form.button(self.form.row(files), "Open subtitles folder",
                                                 self._open_subtitles, glyph="folder")

    def _diagnostics(self, clear, exit_app, logs, dump_threads):
        self.diagnostics = DiagnosticsPage(
            self.form, self.nav.pages["Diagnostics"], self.state_model,
            models=self.models, recheck=self._recheck_models, clear=clear, exit_app=exit_app,
            logs=logs, dump_threads=dump_threads,
        )

    def _shortcuts(self):
        parent = self.pages["Shortcuts"]
        self.form.label(parent, "Shortcuts work while either window is active.", font=self.ui.small,
                    base=theme.SURFACE, tone=theme.MUTED, pady=(0, 13))
        for group in (
            (("Start or stop", "F8"), ("Start or stop", "Ctrl + Space"),
             ("Clear display", "Ctrl + L"), ("Exit application", "Ctrl + Q")),
            (("Settings", "Ctrl + ,"), ("Toggle toolbar", "Ctrl + H"),
             ("Borderless window", "F11"), ("Shortcuts", "Ctrl + /"),
             ("Switch pages", "Ctrl + Tab"), ("Close settings", "Esc")),
        ):
            card = self.ui.card(parent, pady=(0, self.ui.px(13)))
            for index, (text, key) in enumerate(group):
                if index:
                    self.form.divider(card)
                row = self.form.row(card, pad=7)
                self.form.label(row, key, font=self.ui.font(13, True), tone=theme.ACCENT,
                            pack=False, wrap=False).pack(side="right", padx=(self.ui.px(8), 0))
                self.form.label(row, text)
        self.form.label(parent, "Drag to move. Double-click to toggle controls. Right-click for settings.",
                    font=self.ui.small, tone=theme.MUTED, base=theme.SURFACE)

    def select_page(self, name):
        if name == self.nav.active:
            return "break"
        if name in self._pending_pages:
            self._pending_pages[name]()
            del self._pending_pages[name]
        self.nav.select(name)
        self._update_title()
        self.sync()
        return "break"

    def _update_title(self):
        self.window.title(f"{self.tr('Settings')} · {self.tr('Live Subtitles')}")

    def _confirm_reset(self, page: str, callback: Callable[[str], None]) -> None:
        from tkinter import messagebox
        from ..fault_diagnostics import pause_gui_watchdog
        if page == "General" and not self._can_change_microphone():
            return
        language = self.state_model.ui_language
        with pause_gui_watchdog():
            confirmed = messagebox.askyesno(
                translate("Reset this page", language),
                translate("Reset only this page? Interface language and other pages are kept.", language),
                parent=self.window, default="no",
            )
        if confirmed and self.exists():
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
            self.models.recheck()
            self._sync_model_controls(self.is_running())

    def _sync_model_controls(self, running: bool) -> None:
        has_input = "General" not in self._pending_pages
        if not (has_input or self.diagnostics):
            return
        report = self.models.snapshot() if self.models else None
        if self.diagnostics:
            self.diagnostics.sync(report, running)
        if not has_input:
            return
        if report is None:
            self.input_model_status.configure(text=self.tr("Demo mode · no microphone or models required."))
            return
        attention = not report.ready and not self.state_model.checking_assets
        self.input_model_status.configure(
            text=self.tr(model_status(report, self.state_model)),
            foreground=theme.ERROR if attention else theme.MUTED)
        if self.input_model_help is not None:
            self.form.display(self.input_model_help, attention, anchor="w", pady=self.ui.px(5),
                          after=self.input_model_status)

    def _sync_visibility_note(self):
        state = self.state_model
        hidden = state.opacity == 0 or state.text_opacity == 0
        text = ("Background and text are hidden. Settings stay available." if state.opacity == state.text_opacity == 0
                else "Text is hidden. Increase text opacity to see captions." if state.text_opacity == 0
                else "Background and controls are hidden. Right-click the captions for settings.")
        self.visibility_note.configure(text=self.tr(text) if hidden else "")
        # Adding the warning above the slider would move it under the pointer.
        self.form.display(self.visibility_note, hidden, fill="x", pady=(self.ui.px(8), 0))

    def _defer(self, callback: Callable[[], Any], delay: int | None = None) -> None:
        job = None

        def invoke() -> None:
            if job is not None:
                self._timers.discard(job)
            if self.exists():
                callback()

        job = self.window.after_idle(invoke) if delay is None else self.window.after(delay, invoke)
        if job is not None:
            self._timers.add(job)

    def _dispose(self, event: Any) -> None:
        if event.widget is not self.window:
            return
        self.state_model.settings_visible = False
        self.hints.dismiss()
        for job in self._timers:
            self.window.after_cancel(job)
        self._timers.clear()

    def exists(self) -> bool:
        try:
            return bool(self.window.winfo_exists())
        except self.tk.TclError:
            return False

    def is_visible(self) -> bool:
        if not self.exists():
            return False
        try:
            return str(self.window.state()) not in {"withdrawn", "iconic"}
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
        for name, variable in self._checks.items():
            if variable.get() != self._checked(name):
                variable.set(self._checked(name))
        if "Appearance" not in self._pending_pages:
            self._sync_appearance(localized)
        if "General" not in self._pending_pages:
            self._sync_input()
        if "More" not in self._pending_pages and self.subtitles_status is not None:
            text = state.srt_error or ("Subtitles are saved automatically (SRT)." if state.srt_path
                                       else "SRT recording starts with the next session.")
            self.subtitles_status.config(text=self.tr(text), foreground=theme.ERROR if state.srt_error else theme.TEXT)
        theme.session_action(self.ui, self.start_stop_button, state, running, theme.SIDEBAR)
        self._sync_model_controls(running)

    def _sync_appearance(self, localized):
        state = self.state_model
        self._sync_visibility_note()
        self.form.display(self.source_options, state.show_russian, fill="x")
        self.form.display(self.outline_options, state.text_outline, fill="x")
        self.form.display(self.manual_options, not state.auto_outline_color, fill="x")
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
                self._defer(scale.layout)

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
        self.form.display(self.input_error, bool(state.latest_error and not missing and not repeated), fill="x",
                      pady=(0, self.ui.px(6)), after=self.progress_status)
        if self.input_reset_button is not None:
            self.input_reset_button.configure(
                state="normal" if self._can_change_microphone() else "disabled")

    def show(self) -> None:
        if not self.exists():
            return
        self.minimized = False
        previous = self.window.state()
        if previous != "zoomed":
            self.window.deiconify()
        if self.last_geometry and previous == "withdrawn" and self.window.state() != "zoomed":
            self.window.geometry(self.last_geometry)
        self.sync()
        self.window.attributes("-alpha", 1.0)
        self.window.attributes("-topmost", bool(self.state_model.topmost))
        self.window.lift()
        self.state_model.settings_visible = True
        self._defer(lambda: theme.native_chrome(self.window))
        self._defer(self._fit_into_workarea)
        # geometry()/deiconify() are asynchronous WM requests. The idle pass
        # can still see the old position, before the saved geometry is applied.
        # Recheck once after mapping settles; never clamp while the user drags.
        self._defer(self._fit_into_workarea, 100)

    def _fit_into_workarea(self) -> None:
        if not self.exists() or self.window.state() != "normal":
            return
        window = self.window
        rect = (window.winfo_x(), window.winfo_y(), window.winfo_width(), window.winfo_height())
        if min(rect[2:]) <= 1:
            return
        fitted = window_placement(window, self.root, rect, framed=True)
        if fitted != rect:
            x, y, width, height = fitted
            window.geometry(f"{width}x{height}+{x}+{y}")

    def _on_unmap(self, _event: Any) -> None:
        # Windows parks minimized owned windows as tiny bars on the desktop.
        # Withdraw ours and let Tk restore its current normal/zoomed placement.
        if self.window.state() == "iconic":
            self.hide(minimized=True)

    def hide(self, *, minimized: bool = False) -> None:
        self.minimized = minimized
        if not self.exists():
            self.state_model.settings_visible = False
            return
        try:
            if self.window.state() == "withdrawn":
                return
            if minimized:
                # Do not suppress the next taskbar activation as Close does.
                self.last_geometry = None
            elif self._on_hide is not None:
                self._on_hide()
            self.hints.dismiss()
            if self.window.state() == "normal" and self.window.winfo_width() > 1 and self.window.winfo_height() > 1:
                self.last_geometry = str(self.window.geometry())
            self.window.withdraw()
        finally:
            self.state_model.settings_visible = False
