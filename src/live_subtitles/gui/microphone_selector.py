"""No-Tk microphone selection state for the live subtitle settings panel."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from ..audio.recording import (
    AudioDevice,
    AudioDeviceError,
    refresh_idle_input_devices,
    resolve_input_device,
)
from .controller import sanitize_message
from .i18n import translate


MICROPHONE_FAILURE = "Unable to start with the selected microphone: "


@dataclass(frozen=True)
class MicrophoneChoice:
    """One display choice whose identity is always a PortAudio device index."""

    device_index: int | None
    label: str
    available: bool = True
    device: AudioDevice | None = None

    def name(self, language: str) -> str:
        if not self.available:
            name = f"#{self.device_index}" if self.device_index is not None else self.label
            return f"{name} · {translate('Unavailable', language)}"
        if self.device_index is None:
            return translate(self.label, language)
        return self.device.name if self.device else self.label

    def menu_label(self, language: str) -> str:
        if self.device is None:
            return self.name(language)
        # The same physical input can be offered by several Windows APIs.
        # Preserve both distinguishing identifiers even in a narrow picker.
        host = self.device.host_api.removeprefix("Windows ")
        label = " · ".join(filter(None, (f"#{self.device_index}", host, self.device.name)))
        if self.device.is_default:
            label += f"  ({translate('Default', language)})"
        return label


@dataclass(frozen=True)
class MicrophoneSelectorSnapshot:
    """Immutable view data consumed by the Tk settings panel."""

    choices: tuple[MicrophoneChoice, ...]
    selected_index: int | None
    selected_position: int
    status: str
    query_error_type: str | None = None
    problem: bool = False

    @property
    def selected(self) -> MicrophoneChoice:
        return self.choices[self.selected_position]

    def detail(self, language: str) -> str:
        if self.problem:
            return translate(self.status, language)
        device = self.selected.device
        if self.selected_index is None:
            device = next((c.device for c in self.choices if c.device and c.device.is_default), None)
        if not device:
            return translate(self.status, language)
        channels = device.max_input_channels
        layout = (translate("Mono", language) if channels == 1 else
                  translate("Stereo", language) if channels == 2 else
                  translate("{count} channels", language).format(count=channels))
        rate = f"{device.default_sample_rate / 1000:g} kHz"
        return " · ".join(filter(None, (device.name, layout, rate, device.host_api)))


def format_device_label(device: AudioDevice) -> str:
    """Format a readable label without using it as device identity."""

    channels = "channel" if device.max_input_channels == 1 else "channels"
    rate = round(device.default_sample_rate)
    default = " [default]" if device.is_default else ""
    host = f", {device.host_api}" if device.host_api else ""
    return (
        f"{device.index} — {device.name} "
        f"({device.max_input_channels} {channels}, {rate} Hz{host}){default}"
    )


class MicrophoneSelectorModel:
    """Manage process-local input selection without importing or calling Tk."""

    def __init__(
        self,
        selected_index: int | None = None,
        *,
        enumerate_devices: Callable[[], list[AudioDevice]] = refresh_idle_input_devices,
    ) -> None:
        self.selected_index = selected_index
        self._enumerate_devices = enumerate_devices
        self._selected_device: AudioDevice | None = None
        self._pending_preference: tuple[str, str] | None = None
        self._unique_name = False
        self._devices: tuple[AudioDevice, ...] = ()
        self._query_error: str | None = None
        self._query_error_type: str | None = None
        self._has_refreshed = False

    @property
    def has_refreshed(self) -> bool:
        return self._has_refreshed

    def preference_name(self) -> str:
        if self._pending_preference:
            return self._pending_preference[0]
        return self._selected_device.name if self._selected_device else ""

    def preference_host_api(self) -> str:
        if self._pending_preference:
            return self._pending_preference[1]
        return self._selected_device.host_api if self._selected_device else ""

    def restore_name(self, name: str, host_api: str = "") -> bool:
        """Keep a missing preference until refresh succeeds or the user picks another input."""
        self.selected_index = None
        self._selected_device = None
        self._pending_preference = (name, host_api)
        self.refresh()
        return self._selected_device is not None

    def select(self, device_index: int | None) -> MicrophoneSelectorSnapshot:
        """Select by index only; callers decide when mutation is permitted."""

        self._pending_preference = None
        self.selected_index = device_index
        self._remember(next((d for d in self._devices if d.index == device_index), None))
        return self.snapshot()

    def _remember(self, device: AudioDevice | None) -> None:
        self._selected_device = device
        if device is not None:
            self.selected_index = device.index
            self._unique_name = sum(device.same_endpoint_name(d) for d in self._devices) == 1

    def refresh(self) -> MicrophoneSelectorSnapshot:
        """Re-enumerate and follow an explicit microphone across index changes."""

        self._has_refreshed = True
        try:
            self._devices = tuple(self._enumerate_devices())
        except AudioDeviceError as exc:
            self._query_error = sanitize_message(exc)
            self._query_error_type = type(exc).__name__
        else:
            self._query_error = None
            self._query_error_type = None
            if self._pending_preference:
                name, api = self._pending_preference
                matches = [d for d in self._devices if d.name == name and (not api or d.host_api == api)]
                if len(matches) == 1:
                    self._remember(matches[0])
                    self._pending_preference = None
            elif self._selected_device is None:
                self._remember(next((d for d in self._devices if d.index == self.selected_index), None))
            else:
                matches = [d for d in self._devices if self._selected_device.same_endpoint_name(d)]
                found = (matches[0] if self._unique_name and len(matches) == 1 else
                         next((d for d in matches if d.index == self.selected_index), None))
                if found is not None:
                    self._remember(found)
        return self.snapshot()

    def validate_selection(self) -> AudioDevice:
        """Resolve the current choice immediately before starting a session."""

        snapshot = self.refresh()
        if snapshot.problem:
            raise AudioDeviceError(snapshot.status)
        return resolve_input_device(self._devices, self.selected_index)

    def snapshot(self) -> MicrophoneSelectorSnapshot:
        choices = [MicrophoneChoice(None, "System default")]
        choices.extend(
            MicrophoneChoice(device.index, format_device_label(device), device=device)
            for device in self._devices
        )

        selected_position = next(
            (
                position
                for position, choice in enumerate(choices)
                if choice.device_index == self.selected_index and (
                    self._selected_device is None or self._selected_device in self._devices
                )
            ),
            -1,
        )
        selected_available = selected_position >= 0 and self._pending_preference is None
        if not selected_available:
            choices.append(
                MicrophoneChoice(
                    self.selected_index,
                    self.preference_name() or f"#{self.selected_index}",
                    available=False,
                )
            )
            selected_position = len(choices) - 1

        problem = True
        if self._query_error is not None:
            status = f"Unable to query microphone devices: {self._query_error}"
        elif not self._devices:
            status = "No microphone input devices are available."
        elif not selected_available:
            status = (
                "Selected microphone is no longer available. "
                "Refresh and choose another device."
            )
        elif self.selected_index is None and not any(d.is_default for d in self._devices):
            status = "No default microphone. Choose an input above."
        else:
            problem = False
            selected_label = choices[selected_position].label
            status = f"Selected for next session: {selected_label}"

        return MicrophoneSelectorSnapshot(
            choices=tuple(choices),
            selected_index=self.selected_index,
            selected_position=selected_position,
            status=status,
            query_error_type=self._query_error_type,
            problem=problem,
        )
