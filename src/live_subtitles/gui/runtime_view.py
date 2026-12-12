"""Present verified translation state independently of the user's next-session choice."""
from __future__ import annotations

import os

from ..translation.devices import DEVICE_ENV, MODES, Reason, TranslationRuntime, device_override
from . import settings_theme as theme
from .i18n import translate

_MODE_LABELS = {"auto": "Auto · Dedicated GPU or CPU", "shared": "Shared-memory GPU", "cpu": "CPU only"}
_REASONS = {
    Reason.FORCED_CPU: "CPU selected.",
    Reason.NO_PLUGIN: "The Vulkan component is missing.",
    Reason.INVALID_PLUGIN: "The Vulkan component failed verification.",
    Reason.PROBE_FAILED: "Could not check Vulkan devices.",
    Reason.NO_DEVICE: "No matching Vulkan device was found.",
    Reason.SHARED_ONLY: "Only shared graphics found. Select them below to try GPU translation.",
    Reason.LOW_MEMORY: "Less than 3 GiB of GPU memory is available.",
    Reason.START_FAILED: "GPU startup failed. Switched to CPU.",
    Reason.UNCONFIRMED: "GPU layer placement was not confirmed. Switched to CPU.",
    Reason.DISCONNECTED: "GPU translation stopped responding. Switched to CPU.",
}


def runtime_label(runtime: TranslationRuntime | None, language: str) -> str:
    if runtime is None:
        return translate("Translation device", language)
    if runtime.accelerated:
        return f"{translate('GPU translation', language)} · {runtime.name}"
    if runtime.device == "cpu":
        return translate("CPU translation", language)
    return translate("Translation interrupted", language)


def runtime_detail(runtime: TranslationRuntime, language: str) -> str:
    if runtime.accelerated:
        return f"{runtime.device}  ·  {translate('GPU layers', language)}  {runtime.layers}/{runtime.total_layers}"
    if runtime.device == "cpu":
        return translate(_REASONS[runtime.reason] if runtime.reason else "CPU translation", language)
    return translate("Reconnecting on the next request.", language)


class TranslationPanel:
    """No discovery, filesystem access or model control takes place on Tk."""

    def __init__(self, form, parent, state):
        self.state = state
        self.ui = ui = form.ui
        self.override = device_override(os.environ.get(DEVICE_ENV))
        card = form.section(parent, "Translation device", first=True)
        self.heading = form.label(card, "", font=ui.strong, pady=(6, 2))
        self.details = form.label(card, "", tone=theme.MUTED, font=ui.small, pack=False)
        self.rule = ui.tk.Frame(card, height=1, background=theme.LINE)
        self.rule.pack(fill="x", pady=(ui.px(6), 0))
        self.picker = ui.ttk.Combobox(card, style="Live.TCombobox", takefocus=True,
                                      font=ui.body, width=10, state="readonly", exportselection=False)
        self.picker.pack(fill="x", pady=(ui.px(10), ui.px(7)))
        self.picker.bind("<<ComboboxSelected>>", self._select)
        self.picker.bind("<MouseWheel>", lambda _e: "break")
        self.note = form.label(card, "", tone=theme.MUTED, font=ui.small, pady=(0, 5))
        self._locked = True

    def _select(self, _event):
        index = self.picker.current()
        if not self._locked and 0 <= index < len(MODES):
            self.state.translation_mode = MODES[index]
            self._sync_note()

    def _sync_note(self):
        text = self.ui.tr("Voice detection and recognition use the CPU.")
        if self.override:
            text += f"  {self.ui.tr('Set by environment variable')} · {DEVICE_ENV}={self.override}"
        elif self.state.translation_mode == "shared":
            text += "  " + self.ui.tr("Shared graphics use system memory and may be slower than the CPU.")
        self.note.configure(text=text)

    def sync(self, running):
        state, ui = self.state, self.ui
        status = state.translation_runtime
        if status:
            self.heading.configure(text=runtime_label(status, state.ui_language),
                                   foreground=theme.GREEN if status.accelerated else theme.TEXT)
            self.details.configure(text=runtime_detail(status, state.ui_language))
            if not self.details.winfo_manager():
                self.details.pack(fill="x", before=self.rule, pady=(0, ui.px(3)))
        else:
            text = "Checking translation device…" if state.preparing else "Checked when you start subtitles."
            self.heading.configure(text=ui.tr(text), foreground=theme.MUTED)
            self.details.pack_forget()
        self._locked = bool(self.override or running or state.preparing or state.stopping)
        values = [ui.tr(_MODE_LABELS[m]) for m in MODES]
        mode = self.override or state.translation_mode
        if mode not in MODES:
            values.append(mode)
        self.picker.configure(values=values, state="disabled" if self._locked else "readonly")
        self.picker.current(MODES.index(mode) if mode in MODES else len(MODES))
        self._sync_note()
