from __future__ import annotations

from dataclasses import dataclass, replace
from pathlib import Path

import pytest

from live_subtitles.audio.recording import AudioDevice, AudioDeviceError
from live_subtitles.gui.microphone_selector import MicrophoneSelectorModel


def device(
    index: int,
    name: str = "Microphone",
    *,
    channels: int = 1,
    default: bool = False,
) -> AudioDevice:
    return AudioDevice(index, name, channels, 48_000.0, default)


def test_saved_microphone_restores_new_index_but_never_guesses_duplicate_names():
    model = MicrophoneSelectorModel(3, enumerate_devices=lambda: [device(11, "USB")])
    assert model.restore_name("USB")
    assert model.selected_index == 11
    assert model.preference_name() == "USB"
    model = MicrophoneSelectorModel(enumerate_devices=lambda: [device(3, "USB"), device(9, "USB")])
    assert not model.restore_name("USB")
    assert model.selected_index is None
    assert not model.restore_name("unplugged")


def test_restore_keeps_explicit_endpoint_across_missing_devices_and_ambiguous_windows_apis():
    devices = [device(0, "Laptop", default=True), replace(device(2, "USB"), host_api="MME")]
    model = MicrophoneSelectorModel(enumerate_devices=lambda: devices)
    assert not model.restore_name("USB", "Windows WASAPI")
    assert not model.snapshot().selected.available
    assert "USB" in model.snapshot().selected.name("en")
    assert (model.preference_name(), model.preference_host_api()) == ("USB", "Windows WASAPI")
    with pytest.raises(AudioDeviceError, match="no longer available"):
        model.validate_selection()
    devices.append(replace(device(7, "USB"), host_api="Windows WASAPI"))
    assert model.validate_selection().index == 7
    assert model.preference_host_api() == "Windows WASAPI"
    devices.append(replace(devices[-1], index=8))
    assert not model.restore_name("USB", "Windows WASAPI")
    assert model.snapshot().problem
    model.select(None)
    assert model.validate_selection().index == 0
    assert not model.preference_name()


def test_system_default_is_none_and_specific_choices_keep_portaudio_indexes() -> None:
    model = MicrophoneSelectorModel(
        enumerate_devices=lambda: [device(3, default=True), device(8)],
    )
    snapshot = model.refresh()
    assert snapshot.choices[0].label == "System default"
    assert snapshot.choices[0].device_index is None
    assert [choice.device_index for choice in snapshot.choices] == [None, 3, 8]
    assert "[default]" in snapshot.choices[1].label


def test_duplicate_names_remain_distinct_by_index() -> None:
    model = MicrophoneSelectorModel(
        enumerate_devices=lambda: [device(2, "Same name"), device(9, "Same name")]
    )
    snapshot = model.refresh()
    assert snapshot.choices[1].device_index == 2
    assert snapshot.choices[2].device_index == 9
    assert snapshot.choices[1].label.startswith("2 — Same name")
    assert snapshot.choices[2].label.startswith("9 — Same name")


def test_localized_menu_retains_device_identity_and_readable_audio_information():
    devices = [replace(device(2, "USB", channels=4), host_api="Windows WASAPI"),
               replace(device(10, "USB", default=True), host_api="MME")]
    model = MicrophoneSelectorModel(enumerate_devices=lambda: devices)
    snapshot = model.refresh()
    assert snapshot.selected.name("zh") == "系统默认"
    assert snapshot.detail("ru") == "USB · Моно · 48 kHz · MME"
    assert snapshot.choices[1].menu_label("en") == "#2 · WASAPI · USB"
    assert snapshot.choices[2].menu_label("en") == "#10 · MME · USB  (Default)"
    assert model.select(2).detail("zh") == "USB · 4 声道 · 48 kHz · Windows WASAPI"
    assert model.select(23).selected.name("zh") == "#23 · 不可用"
    devices.pop()
    model.select(None)
    assert model.refresh().problem
    with pytest.raises(AudioDeviceError, match="No default microphone"):
        model.validate_selection()
    assert not model.select(2).problem


def test_refresh_reenumerates_and_preserves_selection_by_index_after_reorder() -> None:
    calls = 0
    inventories = [
        [device(4), device(7)],
        [device(7), device(4)],
    ]

    def enumerate_devices() -> list[AudioDevice]:
        nonlocal calls
        result = inventories[calls]
        calls += 1
        return result

    model = MicrophoneSelectorModel(7, enumerate_devices=enumerate_devices)
    model.refresh()
    snapshot = model.refresh()
    assert calls == 2
    assert snapshot.selected_index == 7
    assert snapshot.choices[snapshot.selected_position].device_index == 7


def test_disappeared_device_is_unavailable_without_automatic_reselection() -> None:
    inventories = iter([[device(4), device(7)], [device(4)]])
    model = MicrophoneSelectorModel(7, enumerate_devices=lambda: next(inventories))
    model.refresh()
    snapshot = model.refresh()
    assert snapshot.selected_index == 7
    assert not snapshot.choices[snapshot.selected_position].available
    assert snapshot.choices[snapshot.selected_position].device_index == 7
    assert "no longer available" in snapshot.status


def test_empty_input_list_keeps_system_default_and_reports_no_devices() -> None:
    snapshot = MicrophoneSelectorModel(enumerate_devices=lambda: []).refresh()
    assert [choice.device_index for choice in snapshot.choices] == [None]
    assert snapshot.status == "No microphone input devices are available."


def test_query_failure_is_sanitized_and_previous_choices_remain_available() -> None:
    @dataclass
    class Inventory:
        fail: bool = False

        def __call__(self) -> list[AudioDevice]:
            if self.fail:
                raise AudioDeviceError(f"failed at {Path.home() / 'private'}")
            return [device(5)]

    inventory = Inventory()
    model = MicrophoneSelectorModel(5, enumerate_devices=inventory)
    model.refresh()
    inventory.fail = True
    snapshot = model.refresh()
    assert "<home>" in snapshot.status
    assert str(Path.home()) not in snapshot.status
    assert snapshot.query_error_type == "AudioDeviceError"
    assert any(choice.device_index == 5 for choice in snapshot.choices)


def test_snapshot_does_not_poll_devices() -> None:
    calls = 0

    def enumerate_devices() -> list[AudioDevice]:
        nonlocal calls
        calls += 1
        return [device(1)]

    model = MicrophoneSelectorModel(enumerate_devices=enumerate_devices)
    model.refresh()
    model.snapshot()
    model.snapshot()
    assert calls == 1


def test_start_validation_uses_current_default_or_explicit_index() -> None:
    current = [device(1, default=True), device(8)]
    model = MicrophoneSelectorModel(enumerate_devices=lambda: current)
    assert model.validate_selection().index == 1
    current[:] = [device(8, default=True)]
    assert model.validate_selection().index == 8
    model.select(8)
    assert model.validate_selection().index == 8


def test_invalid_selection_validation_propagates_controlled_audio_error() -> None:
    def reject() -> list[AudioDevice]:
        raise AudioDeviceError("device unavailable")

    model = MicrophoneSelectorModel(99, enumerate_devices=reject)
    with pytest.raises(AudioDeviceError, match="unavailable"):
        model.validate_selection()


def test_hotplug_tracks_named_input_across_reused_indexes_and_host_apis() -> None:
    realtek = replace(device(1, "Realtek", default=True), host_api="MME")
    usb = replace(device(1, "HyperX", default=True), host_api="MME")
    current = [realtek]
    model = MicrophoneSelectorModel(1, enumerate_devices=lambda: current)
    model.refresh()
    current[:] = [usb, replace(realtek, index=2, is_default=False), replace(usb, index=20, host_api="Windows WASAPI")]
    assert model.refresh().selected_index == 2
    model.select(20)
    current[:] = [usb, replace(realtek, index=20)]
    snapshot = model.refresh()
    assert not snapshot.choices[snapshot.selected_position].available
    assert model.preference_name() == "HyperX"
    with pytest.raises(AudioDeviceError, match="no longer available"):
        model.validate_selection()
    current.append(replace(usb, index=24, host_api="Windows WASAPI"))
    assert model.validate_selection().index == 24
