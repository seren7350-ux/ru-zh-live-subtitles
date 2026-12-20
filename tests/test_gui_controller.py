from __future__ import annotations

import time

import pytest

from live_subtitles.gui.controller import (
    DEMO_LONG_CHINESE,
    DEMO_LONG_RUSSIAN,
    DemoOverlayController,
    GuiEventQueue,
    GuiMetrics,
    sanitize_message,
)
from live_subtitles.gui.events import (
    FatalErrorEvent,
    PreparingEvent,
    RussianConfirmed,
    RussianPreview,
    SegmentErrorEvent,
    StoppedEvent,
    SubtitleEvent,
)


def wait_finished(controller: object) -> None:
    deadline = time.monotonic() + 2.0
    while getattr(controller, "running") and time.monotonic() < deadline:
        time.sleep(0.005)
    assert not getattr(controller, "running")


def test_event_queue_is_bounded_and_ordered() -> None:
    events = GuiEventQueue(8)
    for index in range(8):
        assert events.put(PreparingEvent(str(index), float(index)))
    assert not events.put(PreparingEvent("overflow", 9.0))
    assert [event.message for event in events.drain()] == [str(index) for index in range(8)]
    assert events.high_watermark == 8
    assert events.overflow_count == 1
    assert events.fatal_message is not None


def test_metrics_calculate_median_p95_and_remain_bounded() -> None:
    metrics = GuiMetrics(GuiEventQueue())
    for value in range(9_000):
        metrics.render_latencies.add(float(value))
    snapshot = metrics.snapshot()
    assert metrics.render_latencies.retained_count == 8_192
    assert snapshot.average_render_latency_seconds == pytest.approx(4_499.5)
    assert snapshot.p95_render_latency_seconds > snapshot.median_render_latency_seconds


def test_gui_error_masks_environment_token_without_a_bearer_prefix(monkeypatch):
    monkeypatch.setenv("LLAMA_API_KEY", "private-test-key")
    assert sanitize_message("failure private-test-key") == "failure <redacted-token>"


def test_sanitizer_removes_home_and_temp_paths() -> None:
    from pathlib import Path
    import tempfile

    message = sanitize_message(
        f"bad {Path.home()} and {tempfile.gettempdir()} token hf_abcdefghijkl"
    )
    assert str(Path.home()).lower() not in message.lower()
    assert "<home>" in message
    assert "hf_abcdefghijkl" not in message


def test_demo_emits_events_without_live_session_dependencies() -> None:
    now = [0.0]

    def clock() -> float:
        return now[0]

    def sleeper(seconds: float) -> None:
        now[0] += seconds

    controller = DemoOverlayController(duration=4.1, clock=clock, sleeper=sleeper)
    controller.events.fatal_message = "previous session"
    controller.start()
    wait_finished(controller)
    assert controller.events.fatal_message is None
    events = controller.events.drain()
    assert any(isinstance(event, SubtitleEvent) for event in events)
    assert any(isinstance(event, SegmentErrorEvent) for event in events)
    assert not any(isinstance(event, FatalErrorEvent) for event in events)
    subtitles = [event for event in events if isinstance(event, SubtitleEvent)]
    assert [(event.start_seconds, event.end_seconds) for event in subtitles] == [
        (0.0, 1.5), (2.0, 3.5),
    ]


def test_classroom_demo_previews_complete_pairs_without_a_simulated_failure() -> None:
    now = 0.

    def tick(seconds: float) -> None:
        nonlocal now
        now += seconds

    controller = DemoOverlayController(duration=33., classroom=True, clock=lambda: now, sleeper=tick)
    controller.start()
    wait_finished(controller)
    events = controller.events.drain()
    assert not any(isinstance(event, (SegmentErrorEvent, FatalErrorEvent)) for event in events)
    previews = [e for e in events if isinstance(e, RussianPreview)]
    confirmed = [e for e in events if isinstance(e, RussianConfirmed)]
    subtitles = [e for e in events if isinstance(e, SubtitleEvent)]
    assert len(subtitles) == len(confirmed) == len(previews) >= 7
    assert max(len(e.chinese_text) for e in subtitles) > 50
    assert any("λ" in e.chinese_text for e in subtitles)
    last_end = 0.
    for i, (preview, ru, zh) in enumerate(zip(previews, confirmed, subtitles, strict=True), 1):
        assert preview.created_at < ru.created_at <= zh.created_at
        assert ru.text.startswith(preview.text) and ru.text == zh.russian_text
        assert zh.index == ru.index == i and last_end <= ru.start_seconds < ru.end_seconds
        assert (ru.start_seconds, ru.end_seconds) == (zh.start_seconds, zh.end_seconds)
        last_end = ru.end_seconds


def test_demo_long_subtitles_are_nonempty_full_unicode_acceptance_content() -> None:
    assert len(DEMO_LONG_RUSSIAN) >= 500
    assert len(DEMO_LONG_CHINESE) >= 300
    assert "…" not in DEMO_LONG_RUSSIAN
    assert "…" not in DEMO_LONG_CHINESE


def test_zero_duration_demo_runs_until_explicit_stop() -> None:
    now = [0.0]
    holder: dict[str, DemoOverlayController] = {}

    def clock() -> float:
        return now[0]

    def sleeper(seconds: float) -> None:
        now[0] += seconds
        if now[0] >= 2.2:
            holder["controller"].request_stop()

    controller = DemoOverlayController(duration=0, clock=clock, sleeper=sleeper)
    holder["controller"] = controller
    controller.start()
    wait_finished(controller)
    events = controller.events.drain()
    assert any(isinstance(event, SubtitleEvent) for event in events)
    assert isinstance(events[-1], StoppedEvent)
