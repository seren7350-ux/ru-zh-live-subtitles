"""Direct manipulation and keyboard editing for live integer settings."""
from __future__ import annotations

import ctypes
import math
import sys
import time

from . import artwork
from . import settings_theme as theme


def motion_enabled():
    if sys.platform != "win32":
        return True
    # SPI_GETCLIENTAREAANIMATION honors the Windows animation preference.
    value = ctypes.c_int()
    ok = ctypes.windll.user32.SystemParametersInfoW(0x1042, 0, ctypes.byref(value), 0)
    return bool(ok and value.value)


class SwitchMotion:
    """A short, reversible thumb motion. The setting changes synchronously."""

    def __init__(self, variable, action):
        self.variable, self.action = variable, action
        self.control = None
        self.pending = None
        self.position = float(variable.get())
        self.velocity = 0.0
        self.target = self.position
        self.last = 0.0

    def invoke(self):
        self.action()
        if self.control is None or not hasattr(self.control, "tk"):
            return
        if self.pending:
            self.control.after_cancel(self.pending)
        else:
            self.position = float(not self.variable.get())
        self.target = float(self.variable.get())
        self.last = time.monotonic()
        self._frame()

    def _frame(self):
        assert self.control is not None
        self.pending = None
        now = time.monotonic()
        dt = now - self.last
        self.last = now
        distance = self.position - self.target
        slope = self.velocity + 38 * distance
        decay = math.exp(-38 * dt)
        self.position = self.target + (distance + slope * dt) * decay
        self.velocity = (self.velocity - 38 * slope * dt) * decay
        if (abs(self.position - self.target) < .05 or not self.control.winfo_ismapped()
                or self.variable.get() != self.target or not motion_enabled()):
            self.position, self.velocity = float(self.variable.get()), 0.0
            self.control.configure(style="Live.TCheckbutton")
            return
        step = min(8, max(1, round(9 * self.position)))
        self.control.configure(style=f"Toggle{step}.TCheckbutton")
        self.pending = self.control.after(15, self._frame)


class NumericScale:
    """A single value shared by a native ttk scale, fill and numeric editor."""

    def __init__(self, parent, *, ui, label, unit, minimum, maximum, value, command):
        self.ui, self.minimum, self.maximum = ui, minimum, maximum
        self.command, self.value = command, round(value)
        tk, ttk, px = ui.tk, ui.ttk, ui.px
        self.row = tk.Frame(parent, background=theme.CARD)
        self.row.pack(fill="x", pady=px(7))
        self.label = tk.Label(self.row, text=ui.tr(label), background=theme.CARD, font=ui.body,
                              foreground=theme.TEXT, padx=0, pady=0, anchor="w")
        self.label.pack(side="left")
        self.controls = tk.Frame(self.row, background=theme.CARD)
        self.controls.pack(side="right")
        self._length = px(168)
        self._knob = px(24)
        self._offset = 0
        self._stacked = False
        self._track = tk.PhotoImage(master=parent, width=self._length, height=max(3, px(4)))
        self._draw_track()
        style = self._slider_style()
        self.scale = ttk.Scale(self.controls, from_=minimum, to=maximum, takefocus=True,
                               orient="horizontal", style=style,
                               length=self._length, command=self.changed)
        self.scale.pack(side="left", padx=(0, px(12)))
        self.variable = tk.StringVar(parent, value=str(self.value))
        self.entry = ttk.Spinbox(
            self.controls, from_=minimum, to=maximum, width=4,
            textvariable=self.variable, command=self.commit, font=ui.body,
            style="Live.TSpinbox", justify="center", exportselection=False,
        )
        self.entry.pack(side="left")
        tk.Label(self.controls, text=unit, font=ui.small, width=2, padx=0, pady=0,
                 anchor="e", background=theme.CARD, foreground=theme.MUTED).pack(side="left", padx=(px(3), 0))
        self.entry.bind("<Return>", self.commit)
        self.entry.bind("<FocusOut>", self.commit)
        self.entry.bind("<Escape>", self.revert)
        self.scale.bind("<Button-1>", self.begin_drag)
        self.scale.bind("<B1-Motion>", self.drag)
        self.scale.bind("<ButtonRelease-1>", lambda _e: "break")
        for key, delta in (("Left", -1), ("Down", -1), ("Right", 1), ("Up", 1)):
            self.scale.bind(f"<{key}>", lambda _event, step=delta: self.step(step))
        self.scale.bind("<Home>", lambda _event: self.jump(self.minimum))
        self.scale.bind("<End>", lambda _event: self.jump(self.maximum))
        self.scale.set(self.value)
        self.row.bind("<Configure>", self.layout)

    def _slider_style(self):
        # Each setting has a private, mutable trough image. The native scale
        # retains its own keyboard semantics and a full-size thumb hit target.
        ui = self.ui
        name = f"Value{len(ui.images)}_{id(self)}"
        ui.style.element_create(name + ".track", "image", self._track, sticky="we")
        ui.style.element_create(name + ".slider", "image", ui.image(artwork.thumb, self._knob),
                                ("focus", ui.image(artwork.thumb, self._knob, True)))
        style = name + ".Horizontal.TScale"
        ui.style.layout(style, [(name + ".track", {"sticky": "we", "children": [
            (name + ".slider", {"side": "left", "sticky": ""})]})])
        ui.style.configure(style, background=theme.CARD)
        return style

    def _center(self):
        fraction = (self.value - self.minimum) / (self.maximum - self.minimum)
        return self._knob / 2 + fraction * (self._length - self._knob)

    def _draw_track(self):
        left, right = self._knob // 2, self._length - self._knob // 2
        h = max(3, self.ui.px(4))
        middle = round(self._center())
        if middle > left:
            self._track.put("#4095ff", to=(left, 0, middle, h))
        if middle < right:
            self._track.put("#575b65", to=(middle, 0, right, h))

    def begin_drag(self, event):
        self.scale.focus_set()
        distance = event.x - self._center()
        self._offset = distance if abs(distance) <= self._knob / 2 else 0
        return self.drag(event)

    def drag(self, event):
        fraction = (event.x - self._offset - self._knob / 2) / (self._length - self._knob)
        return self.jump(self.minimum + (self.maximum - self.minimum) * fraction)

    def layout(self, event=None):
        available = event.width if event else self.row.winfo_width()
        required = self.label.winfo_reqwidth() + self.controls.winfo_reqwidth() + self.ui.px(10)
        stacked = available < required
        if stacked == self._stacked:
            return
        self._stacked = stacked
        self.label.pack_forget()
        self.controls.pack_forget()
        self.label.pack(side="top" if stacked else "left", anchor="w")
        self.controls.pack(side="top" if stacked else "right", anchor="e",
                           pady=(self.ui.px(5), 0) if stacked else 0)

    def changed(self, value):
        value = max(self.minimum, min(self.maximum, round(float(value))))
        self.variable.set(str(value))
        if value != self.value:
            self.value = value
            self._draw_track()
            self.command(str(value))

    def set(self, value):
        value = min(self.maximum, max(self.minimum, round(value)))
        self.scale.set(value)
        self.changed(value)

    def sync(self, value):
        """Reconcile external state changes without re-entering the render path."""
        self.value = min(self.maximum, max(self.minimum, round(value)))
        self.scale.set(self.value)
        self.variable.set(str(self.value))
        self._draw_track()

    def step(self, delta):
        return self.jump(self.value + delta)

    def jump(self, value):
        self.set(value)
        return "break"

    def revert(self, _event=None):
        if _event is not None and self.variable.get() == str(self.value):
            return None
        self.variable.set(str(self.value))
        return "break"

    def commit(self, _event=None):
        try:
            value = float(self.variable.get())
            if not self.minimum <= value <= self.maximum:
                raise ValueError
        except (ValueError, OverflowError):
            return self.revert()
        return self.jump(value)
