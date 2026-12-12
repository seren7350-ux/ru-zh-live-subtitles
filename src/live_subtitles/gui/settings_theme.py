"""Shared typography, controls and window materials, in logical pixels."""
from __future__ import annotations

import ctypes
import sys
from typing import Any

from . import artwork
from .dpi import scale_factor

INK = "#111318"
BAR = "#181b21"
SURFACE = "#1e2026"
SIDEBAR = "#17191f"
CARD = "#2a2c33"
LINE = "#3b3d45"
CONTROL = "#40434d"
TEXT = "#f5f6fa"
MUTED = "#b3b7c3"
QUIET = "#999fac"
ACCENT = "#80b9ff"
BLUE = "#1974e8"
SELECTED = "#2c5fbd"
ERROR = "#ff9c95"
GREEN = "#5bdea4"
AMBER = "#fcd17b"


def fit_label(font: Any, text: str, width: int) -> str:
    """Fit by rendered width, retaining the tail of a long endpoint name."""
    if width <= 0 or font.measure(text) <= width:
        return text
    low, high = 0, len(text)

    def shorten(count):
        tail = count // 4
        return text[:count - tail].rstrip() + "…" + (text[-tail:] if tail else "")

    while low < high:
        mid = (low + high + 1) // 2
        if font.measure(shorten(mid)) <= width:
            low = mid
        else:
            high = mid - 1
    return shorten(low)


def native_chrome(window: Any) -> None:
    """Ask DWM for dark system chrome. Unsupported hints are safe to ignore."""
    if sys.platform != "win32" or not hasattr(window, "tk") or not window.winfo_exists():
        return
    from .win32 import bind, window_api
    handle = window_api().GetAncestor(window.winfo_id(), 2)
    if not handle:
        return
    try:
        apply = bind(ctypes.WinDLL("dwmapi"), "DwmSetWindowAttribute", ctypes.c_long,
                     ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p, ctypes.c_uint)
        for attribute, value in ((20, 1), (33, 2), (35, 0x1f1917)):
            apply(handle, attribute, ctypes.byref(ctypes.c_int(value)), 4)
    except (OSError, AttributeError):
        pass


class Theme:
    """One style and image cache per overlay, shared by both windows."""

    def __init__(self, ttk: Any, root: Any, tk: Any) -> None:
        self.tk, self.ttk, self.root = tk, ttk, root
        self.factor = scale_factor(root)
        self.images: dict[tuple, Any] = {}
        self.buttons: dict[tuple, str] = {}
        self._sliders: dict[str, tuple[str, Any]] = {}
        self.style = ttk.Style(root)
        # Inherit native ttk layouts without registering per-window image
        # elements on the shared base theme.
        name = f"Subtitles{root}"
        self.style.theme_create(name, parent="clam")
        self.style.theme_use(name)
        self._fonts: dict[tuple[int, bool], Any] = {}
        self.locale = "en"
        self._chinese = False
        self.body = self.font(14)
        self.small = self.font(13)
        self.strong = self.font(14, True)
        self.title = self.font(22, True)
        self._fields_ready = False

    def px(self, size: float) -> int:
        return round(size * self.factor)

    def _family(self, strong):
        if self._chinese:
            return "Microsoft YaHei UI"
        return "Segoe UI Semibold" if strong else "Segoe UI"

    def font(self, size: int, strong: bool = False) -> Any:
        if not hasattr(self.root, "tk"):
            return self._family(strong), -self.px(size)
        from tkinter.font import Font
        key = size, strong
        if key not in self._fonts:
            self._fonts[key] = Font(root=self.root, family=self._family(strong), size=-self.px(size),
                                    weight="bold" if self._chinese and strong else "normal")
        return self._fonts[key]

    def language(self, language):
        self.locale = language
        if self._chinese != (language == "zh"):
            self._chinese = language == "zh"
            for (_, strong), font in self._fonts.items():
                font.configure(family=self._family(strong),
                               weight="bold" if self._chinese and strong else "normal")

    def tr(self, text):
        from .i18n import translate
        return translate(text, self.locale)

    def image(self, source, *args):
        key = (source, *args)
        if key not in self.images:
            self.images[key] = self.tk.PhotoImage(master=self.root, data=source(*args), format="png")
        return self.images[key]

    def icon(self, name, size=18, color=TEXT, tile=""):
        return self.image(artwork.symbol, name, self.px(size), color, tile)

    def button_icon(self, name, size, color=TEXT):
        # An explicit disabled variant avoids Tk's checkerboard fallback.
        return self.icon(name, size, color), "disabled", self.icon(name, size, QUIET)

    def _plate(self, radius, color, border, base):
        # Tk tiles the center rather than stretching it. A one-pixel tile
        # would issue thousands of GDI copies for every group on Windows.
        return self.image(artwork.plate, 2 * radius + 66, radius, color, border, base)

    def button_style(self, kind: str, base: str, *, small: bool = False) -> str:
        key = kind, base, small
        if key in self.buttons:
            return self.buttons[key]
        # (resting, hover, pressed, foreground). Corners match the containing surface.
        normal, hover, pressed, foreground = {
            "primary": ("#0967d8", "#1171e5", "#1058bc", "#ffffff"),
            "regular": (CONTROL, "#505460", "#373a42", TEXT),
            "quiet": (base, "#363943", "#414552", MUTED),
            "link": (base, "#303e55", "#35486a", ACCENT),
            "nav": (base, "#2a2c33", "#3a3c45", TEXT),
            "current": (SELECTED, "#356acb", "#2755a9", "#ffffff"),
            "tool": (base, "#30343e", "#434854", TEXT),
            "tinted": ("#203953", "#2a486b", "#1e344f", ACCENT),
            "swatch": (base, "#424650", "#4d525e", TEXT),
        }[kind]
        nav = kind in {"nav", "current"}
        icon = kind in {"tool", "tinted", "swatch"}
        radius = self.px(7 if small else 9)
        element = f"Live{len(self.buttons)}.border"
        style = element.partition(".")[0] + ".TButton"
        self.buttons[key] = style
        frame = lambda color, edge="": self._plate(radius, color, edge, base)
        self.style.element_create(
            element, "image", frame(normal),
            ("disabled", frame(base if normal == base else "#32353c")),
            ("pressed", frame(pressed)), ("focus", frame(normal, TEXT if kind in {"primary", "current"} else ACCENT)),
            ("active", frame(hover)), border=radius + 1, padding=0, sticky="nswe", width=0, height=0,
        )
        self.style.layout(style, [(element, {"sticky": "nswe", "children": [
            ("Button.padding", {"sticky": "nswe", "children": [
                ("Button.label", {"sticky": "nswe"}),
            ]}),
        ]})])
        if icon:
            hpad = vpad = 2 if kind == "swatch" else (6 if small else 8)
        else:
            hpad, vpad = (10, 8) if nav else (10, 5) if small else (14, 7)
        self.style.configure(
            style, background=base, foreground=foreground, relief="flat",
            padding=(self.px(hpad), self.px(vpad)), anchor="w" if nav else "center",
            font=(self.small if small else self.body) if kind != "primary" else self.strong,
            width=0, shiftrelief=0, space=self.px(9 if nav else 5),
        )
        self.style.map(style, foreground=[("disabled", QUIET), ("active", TEXT)])
        return style

    def button(self, parent, text, command, *, kind="regular", base=SURFACE,
               glyph="", icon_only=False, small=False, image=None, **options):
        if glyph:
            image = self.button_icon(glyph, 16 if small else 19, ACCENT if kind == "link" else TEXT)
        if image is not None:
            options.update(image=image, compound="none" if icon_only else "left")
        button = self.ttk.Button(parent, text=self.tr(text), command=command, takefocus=True,
                                 style=self.button_style(kind, base, small=small), **options)
        button.bind("<Return>", lambda _event: self._invoke(button))
        return button

    @staticmethod
    def _invoke(button):
        button.invoke()
        return "break"

    def card(self, parent, *, pady=0):
        outer = self.ttk.Frame(parent, style="Group.TFrame")
        outer.pack(fill="x", pady=pady)
        body = self.tk.Frame(outer, background=CARD)
        body.pack(fill="x", padx=self.px(16), pady=self.px(6))
        return body

    def slider_style(self, key: str, length: int, knob: int) -> tuple[str, Any]:
        # ttk elements live as long as the theme. Keep one mutable track per
        # setting so rebuilding the window never registers duplicate elements.
        if key not in self._sliders:
            name = f"Value{len(self._sliders)}"
            track = self.tk.PhotoImage(master=self.root, width=length, height=max(3, self.px(4)))
            self.style.element_create(name + ".track", "image", track, sticky="we")
            self.style.element_create(name + ".slider", "image", self.image(artwork.thumb, knob),
                                      ("focus", self.image(artwork.thumb, knob, True)))
            style = name + ".Horizontal.TScale"
            self.style.layout(style, [(name + ".track", {"sticky": "we", "children": [
                (name + ".slider", {"side": "left", "sticky": ""})]})])
            self.style.configure(style, background=CARD)
            self._sliders[key] = style, track
        return self._sliders[key]

    def fields(self) -> None:
        if self._fields_ready:
            return
        self._fields_ready = True
        px = self.px
        style = self.style
        root = self.root
        for option, value in (("background", CARD), ("foreground", TEXT),
                              ("font", self.body), ("selectBackground", SELECTED),
                              ("selectForeground", TEXT)):
            root.option_add(f"*TCombobox*Listbox.{option}", value)
        radius = px(12)
        style.element_create("Group.panel", "image", self._plate(radius, CARD, "#35373f", SURFACE),
                             border=radius + 1, sticky="nswe", width=0, height=0)
        style.layout("Group.TFrame", [("Group.panel", {"sticky": "nswe"})])
        style.configure("Group.TFrame", background=SURFACE)

        def toggle(position, color, focus=False):
            return self.image(artwork.switch, px(30), position, color, focus)

        style.element_create("Live.switch", "image", toggle(0, "#5e626c"),
                             ("selected", "focus", toggle(1, BLUE, True)),
                             ("focus", toggle(0, "#5e626c", True)),
                             ("selected", "pressed", toggle(1, "#135fca")),
                             ("selected", "active", toggle(1, "#318af8")),
                             ("selected", toggle(1, BLUE)), ("pressed", toggle(0, "#484c56")),
                             ("active", toggle(0, "#727682")))
        style.layout("Live.TCheckbutton", [("Live.switch", {"sticky": ""})])
        style.configure("Live.TCheckbutton", background=CARD)
        style.map("Live.TCheckbutton", background=[("active", CARD), ("pressed", CARD)])
        for step in range(1, 9):
            position = step / 9
            color = "#" + "".join(f"{round(a + (b - a) * position):02x}" for a, b in
                                    zip(bytes.fromhex("5e626c"), bytes.fromhex(BLUE[1:])))
            element = f"Toggle{step}.switch"
            name = f"Toggle{step}.TCheckbutton"
            style.element_create(element, "image", toggle(position, color))
            style.layout(name, [(element, {"sticky": ""})])
            style.configure(name, background=CARD)
            style.map(name, background=[("active", CARD)])

        for name, base in (("Live", CARD), ("Language", SIDEBAR), ("Search", SURFACE)):
            field = "#363941" if name == "Live" else "#272931"
            edge = px(7)
            element = name + ".entry"
            style.element_create(element, "image", self._plate(edge, field, "#494d57", base),
                                 ("disabled", self._plate(edge, base, LINE, base)),
                                 ("focus", self._plate(edge, field, ACCENT, base)),
                                 ("active", self._plate(edge, "#3c404a", "#595e6a", base)),
                                 border=edge + 1, padding=0, sticky="nswe", width=0, height=0)
            common = dict(background=base, fieldbackground=field, foreground=TEXT,
                          insertcolor=TEXT, selectbackground=SELECTED, selectforeground=TEXT,
                          padding=(px(9), px(6)))
            if name != "Language":
                style.layout(name + ".TEntry", [(element, {"sticky": "nswe", "children": [
                    ("Entry.padding", {"sticky": "nswe", "children": [
                        ("Entry.textarea", {"sticky": "nswe"})]})]})])
                style.configure(name + ".TEntry", **common)
            if name == "Live":
                style.layout("Live.TSpinbox", [(element, {"sticky": "nswe", "children": [
                    ("Spinbox.padding", {"sticky": "nswe", "children": [
                        ("null", {"side": "right", "sticky": "", "children": [
                            ("Spinbox.uparrow", {"side": "top", "sticky": "e"}),
                            ("Spinbox.downarrow", {"side": "bottom", "sticky": "e"})]}),
                        ("Spinbox.textarea", {"sticky": "nswe"}),
                    ]}),
                ]})])
                style.configure("Live.TSpinbox", **{**common, "padding": (px(6), px(4)),
                                "arrowsize": px(11), "arrowcolor": TEXT, "background": field,
                                "bordercolor": field, "darkcolor": field, "lightcolor": field})
            if name == "Search":
                continue
            combo = name + ".TCombobox"
            arrow = name + ".arrows"
            style.element_create(arrow, "image", self.icon("chevrons", 16, MUTED))
            style.layout(combo, [(element, {"sticky": "nswe", "children": [
                ("Combobox.padding", {"sticky": "nswe", "children": [
                    (arrow, {"side": "right"}),
                    ("Combobox.textarea", {"sticky": "nswe"}),
                ]}),
            ]})])
            style.configure(combo, **common)
            style.map(combo, foreground=[("disabled", MUTED), ("readonly", TEXT)],
                      fieldbackground=[("disabled", base), ("readonly", field)],
                      selectbackground=[("readonly", field)],
                      selectforeground=[("disabled", MUTED), ("readonly", TEXT)])
        style.layout("Live.Vertical.TScrollbar", [("Vertical.Scrollbar.trough", {
            "sticky": "ns", "children": [("Vertical.Scrollbar.thumb", {"expand": True, "sticky": "nswe"})]
        })])
        style.configure("Live.Vertical.TScrollbar", background="#50535e", troughcolor=SURFACE,
                        borderwidth=0, gripcount=0, arrowsize=px(8),
                        darkcolor="#50535e", lightcolor="#50535e", bordercolor=SURFACE)
        style.map("Live.Vertical.TScrollbar", background=[("active", "#747987")])


def install(ttk: Any, root: Any, tk: Any) -> Theme:
    theme = getattr(root, "_live_theme", None)
    if theme is None:
        root._live_theme = theme = Theme(ttk, root, tk)
    return theme


def session_action(ui, button, state, running, base, *, closing=False):
    from .i18n import translate
    text = state.start_stop_label(running, closing=closing)
    glyph, tone, kind = {
        "Start": ("play", "#ffffff", "primary"),
        "Stop": ("stop", "#ff7973", "regular"),
        "Stopping": ("stop", QUIET, "regular"),
        "Cancel": ("close", TEXT, "regular"),
    }[text]
    button.config(text=translate(text, state.ui_language), image=ui.button_icon(glyph, 16, tone),
                  compound="left", style=ui.button_style(kind, base),
                  state="disabled" if closing or state.stopping else "normal")
