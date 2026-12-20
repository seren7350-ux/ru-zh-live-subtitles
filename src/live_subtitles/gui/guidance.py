"""Nonblocking, context-specific help for the overlay and its controls."""
from __future__ import annotations

import math
import time
from typing import Any

from . import artwork
from . import settings_theme as theme
from .i18n import translate
from .state import SRT_SKIPPED
from .workarea import fit_rectangle, work_area


class Tooltips:
    """Shared pointer/keyboard hint. A tooltip never participates in activation."""

    def __init__(self, ui, state):
        self.ui, self.state = ui, state
        self.tip = self.pending = None
        self._owner: Any = None

    def bind(self, widget, text=None, shortcut=""):
        def request(_e):
            self.dismiss()
            self._owner = widget
            self.pending = self.ui.root.after(480, show)

        def show():
            self.pending = None
            if self._owner is not widget or not widget.winfo_exists() or not widget.winfo_viewable():
                return
            label = text() if callable(text) else text or widget.cget("text")
            label = translate(label, self.state.ui_language)
            tk, px = self.ui.tk, self.ui.px
            tip = self.tip = tk.Toplevel(widget, background="#60636e")
            tip.withdraw()
            tip.overrideredirect(True)
            tip.attributes("-topmost", True)
            tk.Label(tip, text=label + (f"    {shortcut}" if shortcut else ""),
                     background="#353841", foreground=theme.TEXT, font=self.ui.small,
                     padx=px(10), pady=px(5), wraplength=px(360)).pack(padx=1, pady=1)
            tip.update_idletasks()
            if self.tip is not tip or not tip.winfo_exists() or not widget.winfo_exists():
                return
            w, h = tip.winfo_reqwidth(), tip.winfo_reqheight()
            x = widget.winfo_rootx() + (widget.winfo_width() - w) // 2
            y = widget.winfo_rooty() - h - px(6)
            area = work_area((x, widget.winfo_rooty(), w, h),
                             (widget.winfo_screenwidth(), widget.winfo_screenheight()))
            if y < area[1]:
                y = widget.winfo_rooty() + widget.winfo_height() + px(6)
            x, y, _, _ = fit_rectangle((x, y, w, h), area)
            tip.geometry(f"+{x}+{y}")
            tip.state("normal")
            self.pending = self.ui.root.after(3500, self.dismiss)

        for event in ("<Enter>", "<FocusIn>"):
            widget.bind(event, request)
        for event in ("<Leave>", "<ButtonPress>", "<FocusOut>", "<Unmap>", "<Destroy>"):
            widget.bind(event, self.dismiss)

    def dismiss(self, _event=None):
        if _event is not None and _event.widget is not self._owner:
            return
        self._owner = None
        if self.pending:
            self.ui.root.after_cancel(self.pending)
            self.pending = None
        tip, self.tip = self.tip, None
        if tip is not None and tip.winfo_exists():
            tip.destroy()


def issue_action(state):
    """Short labels fit on the overlay. The target page retains full details."""
    if state.latest_error:
        error = state.latest_error.lower()
        if state.status == "Model setup required" or error.startswith("model setup required"):
            return "Check model files", "Diagnostics"
        if "microphone" in error or "portaudio" in error or "input device" in error:
            return "Check microphone", "General"
        if error.startswith("translation is catching up"):
            return "Translation is catching up", "Diagnostics"
        return "View error details", "Diagnostics"
    if state.srt_error == SRT_SKIPPED:
        return "Skipped an invalid caption", "More"
    if state.srt_error:
        return "Captions could not be saved", "More"
    return "", ""


def elapsed_label(seconds: float | None) -> str:
    if seconds is None or not math.isfinite(seconds) or seconds < 0:
        return ""
    minutes, seconds_part = divmod(int(seconds), 60)
    hours, minutes_part = divmod(minutes, 60)
    prefix = f"{hours}:" if hours else ""
    return f"{prefix}{minutes_part:02d}:{seconds_part:02d}"


class SessionClock:
    """One one-second callback only while the live toolbar can be seen."""

    def __init__(self, label):
        self.label = label
        self._started = None
        self._scheduled = None
        label.bind("<Destroy>", self._dispose)

    def _dispose(self, _event):
        if self._scheduled:
            self.label.after_cancel(self._scheduled)
            self._scheduled = None
        self._started = None

    def update(self, state):
        if state.listening and self._started is None:
            self._started = time.monotonic()
        if not state.listening:
            self._started = None
        if self._scheduled:
            self.label.after_cancel(self._scheduled)
            self._scheduled = None
        if state.listening and state.toolbar_visible and state.opacity:
            self._tick()
        else:
            self.label.configure(text="")

    def _tick(self):
        if self._started is None:
            return
        self.label.configure(text=elapsed_label(time.monotonic() - self._started))
        self._scheduled = self.label.after(1000, self._tick)


class Stage:
    """An introductory cue inside the real viewport, never a synthetic subtitle."""

    def __init__(self, parent, ui):
        self.parent, self.ui = parent, ui
        self._shown = False
        self._content = None
        self._room = None
        self._state = None
        self._demo = False
        tk = ui.tk
        self.frame = tk.Frame(parent, background=theme.INK)
        self.mark = tk.Label(self.frame, background=theme.INK, padx=0, pady=0)
        self.headline = tk.Label(self.frame, font=ui.font(18, True), background=theme.INK,
                                 foreground=theme.TEXT, padx=0, pady=0)
        self.detail = tk.Label(self.frame, font=ui.small, background=theme.INK,
                               foreground=theme.MUTED, padx=0, pady=0)
        self.wave = ui.image(artwork.waveform, ui.px(31))
        self.mark.configure(image=self.wave)
        parent.bind("<Configure>", self._resize)

    def _resize(self, event):
        px = self.ui.px
        room = (event.height >= px(87), event.height >= px(54), event.width >= px(415))
        if room != self._room:
            self._room = room
            self._layout()
            if self._state is not None:
                self.update(self._state, demo=self._demo)

    def _layout(self):
        if self._room is None:
            return
        tall, medium, wide = self._room
        for label in (self.headline, self.mark, self.detail):
            label.pack_forget()
        if tall:
            self.mark.pack(pady=(0, self.ui.px(5)))
        self.headline.pack()
        if medium:
            self.detail.pack(pady=(self.ui.px(2), 0))
        self.headline.configure(font=self.ui.font(18 if wide else 14, True))

    @property
    def shown(self):
        return self._shown

    def set_presence(self, visible):
        if visible == self._shown:
            return
        self._shown = visible
        if visible:
            self.frame.place(relx=0.5, rely=0.5, anchor="center")
        else:
            self.frame.place_forget()

    def update(self, state, *, demo):
        self._state, self._demo = state, demo
        wide = not self._room or self._room[2]
        tr = lambda text: translate(text, state.ui_language)
        title = "Russian → Chinese"
        hint = "Press F8 to start live captions."
        mark = self.wave
        if state.preparing:
            stage, _, elapsed = state.status.partition(" · ")
            index, title = {
                "Preparing voice detection (VAD)": (0, "Starting voice detection"),
                "Preparing Chinese translation": (1, "Starting translation"),
                "Preparing speech recognition (ASR)": (2, "Starting recognition"),
                "Models ready": (2, "Starting the microphone"),
            }.get(stage, (-1, "Preparing..."))
            mark = self.ui.image(artwork.preparation, self.ui.px(12), index)
            hint = "Russian → Chinese"
            if elapsed:
                hint += " · " + elapsed
        elif state.stopping:
            title = "Stopping..."
            hint = state.status if wide else "Russian → Chinese"
        elif state.listening:
            hint = "Waiting for Russian speech" if not demo else "Demo mode · no microphone or models required."
        elif state.status == "Stopped":
            title = "Stopped"
            hint = "Press F8 to start a new session."
        action, page = issue_action(state)
        if action:
            mark = self.ui.icon("alert", 28, theme.AMBER)
            if page == "General":
                title, hint = "No audio input", "Select an available microphone and try again."
            elif action == "Skipped an invalid caption":
                title, hint = action, SRT_SKIPPED
            elif page == "More":
                title, hint = "Save error", "Check the output folder before restarting."
            elif action == "Check model files":
                title, hint = "Offline models unavailable", "Reinstall the missing files and check again."
            else:
                title = "Listening" if state.listening else state.status
                hint = "Open details below to resolve this issue."
        if not wide:
            if state.preparing or state.stopping:
                hint = tr(state.status).partition(" · ")[2]
            else:
                hint = "" if action else "Demo" if demo else "F8" if not state.listening else "Listening"
        content = tr(title), tr(hint), mark
        if content != self._content:
            self._content = content
            self.headline.configure(text=content[0])
            self.detail.configure(text=content[1])
            self.mark.configure(image=mark)
