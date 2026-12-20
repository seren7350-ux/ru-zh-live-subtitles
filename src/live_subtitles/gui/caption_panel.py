"""Caption presentation settings, independent of microphone and model controls."""
from __future__ import annotations

from typing import Any

from ..caption_options import LAYOUTS, LONG_TEXT, MODES
from . import settings_theme as theme
from .settings_controls import SwitchMotion


_DESCRIPTIONS = {
    "live": "Keep up with speech. Older captions can be skipped on screen. All translations are saved.",
    "reading": "Read every translation in order, even after listening stops.",
    "study": "Keep each Russian sentence with its translation. Press F9 to pause the display.",
}


class CaptionPanel:
    def __init__(self, form, parent, state, on_change):
        self.form, self.ui, self.state, self.on_change = form, form.ui, state, on_change
        self.pickers: dict[str, Any] = {}
        self.values: dict[str, tuple] = {}
        self.labels: dict[str, tuple[str, ...]] = {}
        self.switches: dict[str, Any] = {}
        self.variables: dict[str, Any] = {}

        presentation = form.section(parent, "Caption mode", first=True)
        self._picker(presentation, "Mode", "mode", MODES, ("Live", "Reading", "Study"))
        self.description = form.label(presentation, "", font=self.ui.small, tone=theme.MUTED, pady=(0, 9))
        form.divider(presentation)
        self._picker(presentation, "Chinese layout", "layout", LAYOUTS, ("One line", "Two lines"))
        self._picker(presentation, "Long captions", "long_text", LONG_TEXT, ("Scroll", "Page"))
        form.divider(presentation)
        self._switch(presentation, "Align Russian and Chinese", "strict")
        self._switch(presentation, "Separate live preview when aligned", "separate_preview")
        self._switch(presentation, "Label the Russian preview", "preview_label")

        timing = form.section(parent, "Reading pace")
        self._switch(timing, "Adaptive reading speed", "adaptive")
        self._picker(timing, "Minimum hold", "min_hold", tuple(i / 10 for i in range(10, 41)))
        self._picker(timing, "Live catch-up threshold", "catchup_after", tuple(i / 10 for i in range(20, 81)))
        form.divider(timing)
        self._switch(timing, "Show display backlog", "backlog_hint")
        self._switch(timing, "Show latency", "show_latency")

        engine = form.section(parent, "Recognition and translation")
        self._switch(engine, "Smart segmentation", "smart_segments")
        self._switch(engine, "GPU pretranslation", "pretranslate")
        form.label(engine, "These two options apply the next time you start listening.",
                   font=self.ui.small, tone=theme.MUTED, pady=(4, 7))

    def _picker(self, parent, label, name, values, labels=()):
        ui = self.ui
        row = self.form.row(parent)
        self.labels[name], self.values[name] = labels, values
        picker = self.pickers[name] = ui.ttk.Combobox(
            row, style="Live.TCombobox", state="readonly", takefocus=True, exportselection=False,
            font=ui.body, width=14 if labels else 8, height=8)
        picker.pack(side="right")
        self.form.label(row, label, pack=False).pack(side="left", fill="x", expand=True, padx=(0, ui.px(6)))

        def select(_event):
            index = picker.current()
            if 0 <= index < len(self.values[name]):
                self._change(name, self.values[name][index])
        picker.bind("<<ComboboxSelected>>", select)
        picker.bind("<MouseWheel>", lambda _event: "break")

    def _switch(self, parent, label, name):
        ui = self.ui
        row = self.form.row(parent, pad=5)
        variable = self.variables[name] = ui.tk.BooleanVar(row, value=getattr(self.state.captions, name))
        motion = SwitchMotion(variable, lambda: self._change(name, variable.get()))
        button = self.switches[name] = ui.ttk.Checkbutton(
            row, text=ui.tr(label), variable=variable, command=motion.invoke,
            style="Live.TCheckbutton", takefocus=True)
        motion.attach(button)
        button.pack(side="right")
        text = self.form.label(row, label, pack=False)
        text.pack(side="left", fill="x", expand=True, padx=(0, ui.px(8)))
        text.bind("<ButtonRelease-1>", lambda _event: button.invoke())
        button.bind("<Return>", lambda _event: ui._invoke(button))

    def _change(self, name, value):
        self.state.captions = self.state.captions.updated(name, value)
        self.sync()
        self.on_change()

    def sync(self):
        options, tr = self.state.captions, self.ui.tr
        self.description.configure(text=tr(_DESCRIPTIONS[options.mode]))
        for name, picker in self.pickers.items():
            current = getattr(options, name)
            choices = self.values[name]
            if self.labels[name]:
                labels = tuple(map(tr, self.labels[name]))
            else:
                if current not in choices:
                    choices = self.values[name] = tuple(sorted((*choices, current)))
                labels = tuple(tr("{number} s").format(number=f"{v:g}") for v in choices)
            picker.configure(values=labels)
            picker.current(choices.index(current))
        for name, variable in self.variables.items():
            value = options.aligned if name == "strict" else getattr(options, name)
            if variable.get() != value:
                variable.set(value)
        self.switches["strict"].configure(state="disabled" if options.mode == "study" else "normal")
        self.switches["separate_preview"].configure(state="normal" if options.aligned else "disabled")
        self.pickers["catchup_after"].configure(
            state="readonly" if options.adaptive and options.mode == "live" else "disabled")
