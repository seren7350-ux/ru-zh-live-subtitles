"""Exercise the real Tk window, native text surface and both SRT writers with a classroom export.

The application poll and paint calls run normally. A virtual 50-ms clock advances
over unchanged display states. Optional BMPs and generated SRTs contain private text.
"""

import argparse
import ctypes
import json
import math
from pathlib import Path
import struct
import time
from tkinter import Tk
from zipfile import ZipFile

from replay_reading import load_class, pct95
from live_subtitles.gui.app import GuiRuntime
from live_subtitles.gui.caption_bitmap import CaptionBitmap
from live_subtitles.gui.controller import DemoOverlayController
from live_subtitles.gui.dpi import configure_dpi
from live_subtitles.gui.events import ListeningEvent, RussianConfirmed, StoppedEvent, SubtitleEvent
from live_subtitles.gui.reading import (
    CATCHUP_RATE,
    NORMAL_RATE,
    WAIT_LIMIT,
    reading_seconds,
)
from live_subtitles.gui.state import SubtitleViewState
from live_subtitles.subtitles import CaptionArchive


def wall_clock_pair(runtime, cues, directory):
    """Replay one observed burst at original speed and check persistence during its hold."""
    a, b = next(
        (a, b)
        for a, b in zip(cues, cues[1:])
        if 18 <= len(a.entry.chinese_text) <= 36
        and len(b.entry.chinese_text) < 10
        and b.entry.received_at - a.entry.received_at < 1
    )
    gap = b.entry.received_at - a.entry.received_at
    runtime.clock = runtime.overlay.subtitle_view._clock = time.perf_counter
    runtime.state.begin_session()
    runtime.archive = CaptionArchive(directory, runtime._srt_failure)
    start = runtime.clock()
    runtime.controller.events.put(ListeningEvent("replay", start))
    times = []
    received = 0
    while len(times) < 2 and runtime.clock() - start < 15:
        now = runtime.clock()
        ready = 1 + (now - start >= gap)
        for j in range(received, ready):
            c = (a, b)[j]
            runtime.controller.events.put(
                SubtitleEvent(
                    j + 1,
                    c.entry.russian_text,
                    c.entry.chinese_text,
                    c.duration,
                    None,
                    None,
                    now,
                    c.start,
                    c.start + c.duration,
                )
            )
        runtime._consume_events()
        runtime.root.update()
        if received < 2 and ready == 2:
            assert runtime.state.visible_ids[1] == 1
            assert b.entry.chinese_text in runtime.archive.bilingual.path.read_text(
                "utf8"
            )
        received = ready
        if runtime.state.visible_ids[1] == len(times) + 1:
            times.append(runtime.clock())
        time.sleep(0.05)
    assert len(times) == 2 and times[1] - times[0] >= 1.5
    return dict(
        original_gap=round(gap, 3),
        paint_interval=round(times[1] - times[0], 3),
        second_archived_during_first=True,
    )


def run(archive: Path, output: Path):
    cues, prefs = load_class(archive)
    output.mkdir(exist_ok=False, parents=True)
    configure_dpi()
    root = Tk()
    now = 0.0
    clock = lambda: now
    state = SubtitleViewState(
        **{
            k: v
            for k, v in prefs.items()
            if k not in {"version", "window_rect", "ui_language", "microphone_name"}
        }
    )
    state.ui_language = prefs["ui_language"]
    controller = DemoOverlayController(clock=clock)
    runtime = GuiRuntime(
        root,
        state,
        controller,
        ui_poll_ms=50,
        clock=clock,
        srt_directory=output,
        saved_preferences=prefs,
    )
    runtime.archive = CaptionArchive(output, runtime._srt_failure)
    root.update()
    view = runtime.overlay.subtitle_view
    view._clock = clock
    # Keep the actual window mapped but outside the work area during accelerated replay.
    root.geometry(f"{prefs['window_rect'][2]}x{root.winfo_height()}+-16000+50")
    root.update()
    draw = CaptionBitmap._draw
    wanted = ""

    def capture(bitmap, size, bits, specs, offsets, anchor):
        nonlocal wanted
        draw(bitmap, size, bits, specs, offsets, anchor)
        if wanted:
            w, h = size
            pixels = ctypes.string_at(bits, w * h * 4)
            assert max(pixels[3::4]) > 0
            header = struct.pack("<2sIHHI", b"BM", 54 + len(pixels), 0, 0, 54)
            info = struct.pack(
                "<IiiHHIIiiII", 40, w, -h, 1, 32, 0, len(pixels), 0, 0, 0, 0
            )
            (output / (wanted + ".bmp")).write_bytes(header + info + pixels)
            wanted = ""

    CaptionBitmap._draw = capture

    def snapshot(label):
        nonlocal wanted
        wanted = label
        view._layer._painted_size = None
        view._layer._paint(view._size)
        assert not wanted

    seen, pending_peak, wide, src, delays = [], 0, 0, 0, []
    q = state.reading
    rolling_sample = 0
    widths = []
    try:
        pos = 0
        controller.events.put(ListeningEvent("replay", now))
        while pos < len(cues) or q.pending or not view.chinese_finished():
            deadlines = [cues[pos].entry.received_at] if pos < len(cues) else []
            if not view.chinese_finished():
                # Tick moving text and its tail hold on the same 50 ms grid
                # as scroll_trace, even if the next cue is already queued.
                deadlines.append(now + 0.05)
            elif q.current and q.pending:
                normal = q.started + reading_seconds(q.units, NORMAL_RATE)
                catchup = max(
                    q.started + reading_seconds(q.units, CATCHUP_RATE),
                    q.pending[0].received_at + WAIT_LIMIT,
                )
                deadlines.append(min(normal, catchup))
            now = max(round(now + 0.05, 2), math.ceil((min(deadlines) - 1e-8) * 20) / 20)
            while pos < len(cues) and cues[pos].entry.received_at <= now + 1e-9:
                cue = cues[pos]
                e = cue.entry
                end = cue.start + cue.duration
                controller.events.put(
                    RussianConfirmed(
                        e.index, e.russian_text, cue.start, end, e.received_at
                    )
                )
                controller.events.put(
                    SubtitleEvent(
                        e.index,
                        e.russian_text,
                        e.chinese_text,
                        cue.duration,
                        None,
                        None,
                        e.received_at,
                        cue.start,
                        end,
                    )
                )
                pos += 1
                if pos == len(cues):
                    controller.events.put(StoppedEvent("end of replay", now))
            if q.current and view._lines and view._lines[-1].overflow:
                view._cancel_animation()
                view._tick()
                line = view._lines[-1]
                if view.chinese_finished():
                    assert view._layer._offsets[-1] == round(line.overflow)
                    if q.current.index == rolling_sample:
                        snapshot("overflow-tail")
            old = q.current
            runtime._consume_events()
            root.update_idletasks()
            pending_peak = max(pending_peak, len(q.pending))
            if q.current is not None and q.current is not old:
                item = q.current
                seen.append(item.index)
                assert view._texts[1] == " ".join(item.chinese_text.split())
                assert len(view._lines) == 1 and not view._show_russian
                delays.append(now - item.received_at)
                widths.append(view._size[0])
                if view._lines[-1].overflow:
                    wide += 1
                    if not rolling_sample:
                        rolling_sample = item.index
                        snapshot("overflow-start")
                elif not (output / "single-line.bmp").exists():
                    snapshot("single-line")
            src = state._last_source
        assert seen == list(range(1, len(cues) + 1)) and src == len(cues)
        assert state.status == "Stopped" and state.visible_ids == (len(cues), len(cues))
        with ZipFile(archive) as z:
            (name,) = (n for n in z.namelist() if n.endswith(".srt") and "/" not in n)
            for writer, member in (
                (runtime.archive.bilingual, name),
                (runtime.archive.source, "russian/" + name),
            ):
                assert (
                    writer.path.read_text("utf8").splitlines()
                    == z.read(member).decode("utf-8-sig").splitlines()
                )
        assert all(
            (output / (name + ".bmp")).exists()
            for name in ("single-line", "overflow-start", "overflow-tail")
        )
        assert runtime.exit_code == 0 and controller.metrics.displayed_subtitles == len(
            cues
        )
        result = dict(
            rendered=len(seen),
            archived_both=len(cues),
            waiting_after_paint_peak=pending_peak,
            width_range=[min(widths), max(widths)],
            font_size=view.effective_chinese_font_size,
            wide_cues=wide,
            delay_p95=pct95(delays),
            clock="virtual 50 ms; native Windows paints",
            wall_pair=wall_clock_pair(runtime, cues, output / "wall-pair"),
        )
        print(json.dumps(result))
        (output / "result.json").write_text(json.dumps(result, indent=2) + "\n", "utf8")
    finally:
        CaptionBitmap._draw = draw
        root.destroy()


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("archive", type=Path)
    p.add_argument("out", type=Path)
    args = p.parse_args()
    run(args.archive, args.out)
