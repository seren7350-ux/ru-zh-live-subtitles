"""Shared form layout for settings pages. All dimensions are logical pixels."""
from __future__ import annotations

from . import settings_theme as theme


class SettingsForm:
    def __init__(self, ui):
        self.ui = ui
        self.tk = ui.tk
        self.tr = ui.tr

    def label(self, parent, text, *, tone=theme.TEXT, base=theme.CARD, font=None, wrap=True,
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

    def section(self, parent, title, *, first=False):
        self.label(parent, title, base=theme.SURFACE, font=self.ui.font(13, True), tone=theme.MUTED,
                    pady=(0 if first else 19, 7))
        return self.ui.card(parent)

    def row(self, parent, label="", *, pad=6, pack=True):
        row = self.tk.Frame(parent, background=theme.CARD, pady=self.ui.px(pad))
        if pack:
            row.pack(fill="x")
        if label:
            self.label(row, label, pack=False, wrap=False).pack(side="left")
        return row

    def divider(self, parent):
        self.tk.Frame(parent, height=1, background=theme.LINE).pack(fill="x")

    def button(self, parent, text, command, *, glyph="", kind="regular", side="left"):
        button = self.ui.button(parent, text, command, kind=kind, base=theme.CARD,
                                small=True, glyph=glyph)
        button.pack(side=side, padx=(0, self.ui.px(6)) if side == "left" else 0)
        return button

    @staticmethod
    def display(widget, visible, **options):
        if visible and not widget.winfo_manager():
            widget.pack(**options)
        elif not visible and widget.winfo_manager():
            widget.pack_forget()
