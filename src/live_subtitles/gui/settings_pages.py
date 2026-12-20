"""Modeless companion window. Persistent navigation, local page scrolling."""
from __future__ import annotations

from typing import Any

from . import artwork
from . import settings_theme as theme
from .commands import current_focus
from .workarea import fit_rectangle, work_area


PAGES = {
    "Recent": ("Recent captions", "history", "#008c80"),
    "Appearance": ("Subtitles", "captions", "#1172e0"),
    "Behaviour": ("Caption behaviour", "play", "#147e96"),
    "General": ("Microphone", "mic", "#e03d57"),
    "More": ("Window & files", "window", "#8653de"),
    "Diagnostics": ("Diagnostics", "activity", "#626d82"),
    "Shortcuts": ("Shortcuts", "keyboard", "#626d82"),
}


def place_panel(window, root, px):
    x, y = root.winfo_x(), root.winfo_y()
    width, height = px(760), px(582)
    area = work_area((x, y, root.winfo_width(), root.winfo_height()),
                     (root.winfo_screenwidth(), root.winfo_screenheight()))
    left, top, aw, ah = area
    # Center on the subtitle and leave its real display visible when possible.
    x += (root.winfo_width() - width) // 2
    above, below = y - top, top + ah - y - root.winfo_height()
    gap = px(14)
    y = y - height - px(40) - gap if above >= below else y + root.winfo_height() + gap
    x, y, width, height = fit_rectangle(
        (x, y, width, height), (left + px(8), top + px(4), aw - px(16), ah - px(48)))
    window.geometry(f"{width}x{height}+{x}+{y}")
    window.minsize(min(width, px(546)), min(height, px(320)))


class Page:
    def __init__(self, parent, ui, title, *, scrollable):
        px, tk = ui.px, ui.tk
        self.container = tk.Frame(parent, background=theme.SURFACE)
        self.header = tk.Frame(self.container, background=theme.SURFACE)
        self.header.pack(fill="x", padx=px(26), pady=(px(21), px(15)))
        self.heading = tk.Label(self.header, text=ui.tr(title), font=ui.title, anchor="w", padx=0, pady=0,
                                background=theme.SURFACE, foreground=theme.TEXT)
        self.heading.pack(side="left")
        self.canvas = None
        if not scrollable:
            self.body = tk.Frame(self.container, background=theme.SURFACE)
            self.body.pack(fill="both", expand=True, padx=px(26), pady=(0, px(22)))
            return

        canvas = self.canvas = tk.Canvas(self.container, background=theme.SURFACE,
                                         highlightthickness=0, borderwidth=0, width=px(480), height=px(360))
        scroll = ui.ttk.Scrollbar(self.container, orient="vertical", command=canvas.yview,
                                  style="Live.Vertical.TScrollbar")
        canvas.pack(side="left", fill="both", expand=True)

        def update_scrollbar(first, last):
            scroll.set(first, last)
            overflowing = float(first) > 0.0001 or float(last) < 0.9999
            if overflowing and not scroll.winfo_manager():
                scroll.pack(side="right", fill="y", before=canvas)
            elif not overflowing and scroll.winfo_manager():
                scroll.pack_forget()
        canvas.configure(yscrollcommand=update_scrollbar)
        self.body = tk.Frame(canvas, background=theme.SURFACE, padx=px(26))
        item = canvas.create_window(0, 0, anchor="nw", window=self.body)
        self.body.bind("<Configure>", lambda _e: canvas.configure(
            scrollregion=(0, 0, self.body.winfo_width(), self.body.winfo_height() + px(22))))
        canvas.bind("<Configure>", lambda e: canvas.itemconfigure(item, width=e.width))
        self._wheel_pixels = 0.0

    def wheel(self, delta, px):
        if self.canvas is None:
            return
        first, last = self.canvas.yview()
        if last - first >= 0.9999:
            return
        self._wheel_pixels -= delta * px(48) / 120
        pixels = round(self._wheel_pixels)
        self._wheel_pixels -= pixels
        height = self.body.winfo_height() + px(22)
        self.canvas.yview_moveto(first + pixels / max(1, height))

    def reveal(self, widget, px):
        if self.canvas is None:
            return
        y = widget.winfo_rooty() - self.body.winfo_rooty()
        top = self.canvas.canvasy(0)
        bottom = top + self.canvas.winfo_height()
        if y < top or y + widget.winfo_height() > bottom:
            self.canvas.yview_moveto(max(0, y - px(12)) / max(1, self.body.winfo_height() + px(22)))


class Navigation:
    """Only the selected page is mapped. Never install application-wide bindings."""

    def __init__(self, window, root, ui, select_page):
        self.ui, self.window = ui, window
        tk, px = ui.tk, ui.px
        self.select_page = select_page
        self.active = ""
        self.buttons: dict[str, Any] = {}
        self.pages: dict[str, Page] = {}
        self.small = False
        self.narrow = False
        self.rail = tk.Frame(window, background=theme.SIDEBAR, width=px(194))
        self.rail.pack(side="left", fill="y")
        self.rail.pack_propagate(False)
        tk.Frame(window, background="#101115", width=1).pack(side="left", fill="y")
        self.content = tk.Frame(window, background=theme.SURFACE)
        self.content.pack(side="left", fill="both", expand=True)

        self.brand = tk.Frame(self.rail, background=theme.SIDEBAR)
        self.brand.pack(fill="x", padx=px(12), pady=(px(19), px(22)))
        self.mark = tk.Label(self.brand, image=ui.image(artwork.app_icon, px(40)), padx=0, pady=0,
                             background=theme.SIDEBAR)
        self.mark.pack(side="left", padx=(0, px(8)))
        for text, font, tone in (("Live Subtitles", ui.font(15, True), theme.TEXT),
                                 ("Russian → Chinese", ui.font(11), theme.MUTED)):
            tk.Label(self.brand, text=ui.tr(text), font=font, anchor="w", background=theme.SIDEBAR,
                     foreground=tone, padx=0, pady=0).pack(anchor="w")
        self.list = tk.Frame(self.rail, background=theme.SIDEBAR)
        self.list.pack(fill="x", padx=px(10))
        self.bottom = tk.Frame(self.rail, background=theme.SIDEBAR)
        self.bottom.pack(side="bottom", fill="x", padx=px(16), pady=(0, px(17)))
        for name, (label, icon, color) in PAGES.items():
            button = ui.button(self.list, label, lambda key=name: select_page(key), kind="nav",
                               base=theme.SIDEBAR, image=ui.icon(icon, 23, "#ffffff", color))
            button.pack(fill="x", pady=px(1))
            self.buttons[name] = button
            self.pages[name] = Page(self.content, ui, label, scrollable=name != "Recent")
            button.bind("<Up>", lambda _e: self.step(-1))
            button.bind("<Down>", lambda _e: self.step(1))
        # Ctrl+1 through Ctrl+3 now select caption modes. Keep the
        # remaining 1.1.1 destinations even after inserting a new page.
        for key, page in (("4", "More"), ("5", "Diagnostics"), ("6", "Shortcuts")):
            window.bind(f"<Control-Key-{key}>", lambda _e, target=page: self.activate(target))
        window.bind("<Control-Tab>", lambda _e: self.step(1))
        window.bind("<Control-Shift-Tab>", lambda _e: self.step(-1))
        window.bind("<MouseWheel>", self._wheel)
        window.bind("<FocusIn>", self._reveal)
        self.rail.bind("<Configure>", self._resize)
        self.content.bind("<Configure>", self._resize)
        place_panel(window, root, px)

    def _resize(self, _event):
        px = self.ui.px
        height, width = self.window.winfo_height(), self.window.winfo_width()
        small, narrow = height < px(512), width < px(670)
        if (small, narrow) == (self.small, self.narrow):
            return
        self.small, self.narrow = small, narrow
        self.rail.configure(width=px(168 if narrow else 194))
        if small:
            self.brand.pack_forget()
            self.list.pack_configure(pady=(px(4), 0))
        else:
            self.mark.pack_configure(padx=(0, px(5 if narrow else 8)))
            self.mark.configure(image=self.ui.image(artwork.app_icon, px(32 if narrow else 40)))
            self.brand.pack(fill="x", padx=px(6 if narrow else 12), pady=(px(19), px(22)),
                            before=self.list)
            self.list.pack_configure(pady=0)
        for name, button in self.buttons.items():
            button.configure(padding=(px(6 if narrow else 10), px(2 if small else 8)))
        self.bottom.pack_configure(pady=(0, px(8 if small else 17)))
        for page in self.pages.values():
            page.header.pack_configure(padx=px(16 if narrow else 26),
                                       pady=(px(14), px(12)) if small else (px(21), px(15)))
            if page.canvas is not None:
                page.body.configure(padx=px(16 if narrow else 26))
            else:
                page.body.pack_configure(padx=px(16 if narrow else 26))

    def step(self, delta):
        order = tuple(self.pages)
        return self.activate(order[(order.index(self.active) + delta) % len(order)])

    def activate(self, name):
        """Keep keyboard focus and selection together across page shortcuts."""
        self.select_page(name)
        self.buttons[name].focus_set()
        return "break"

    def select(self, name):
        if self.active == name:
            return
        move_focus = False
        if self.active:
            previous = self.pages[self.active]
            move_focus = self._owns(previous.container, current_focus(self.window))
            previous.container.pack_forget()
            self.buttons[self.active].configure(style=self.ui.button_style("nav", theme.SIDEBAR))
        self.active = name
        self.buttons[name].configure(style=self.ui.button_style("current", theme.SIDEBAR))
        self.pages[name].container.pack(fill="both", expand=True)
        if move_focus:
            self.buttons[name].focus_set()

    @staticmethod
    def _owns(parent, widget):
        while widget is not None:
            if widget is parent:
                return True
            widget = getattr(widget, "master", None)
        return False

    def _wheel(self, event):
        page = self.pages[self.active]
        if page.canvas is not None and self._owns(page.container, event.widget):
            page.wheel(event.delta, self.ui.px)
            return "break"
        return None

    def _reveal(self, event):
        page = self.pages[self.active]
        if page.canvas is not None and self._owns(page.body, event.widget):
            page.reveal(event.widget, self.ui.px)
