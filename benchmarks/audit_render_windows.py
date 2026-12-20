"""Compare native Windows caption bitmaps to independent full-frame rasterization.

Use --offscreen for the pixel and stability checks without capturing the desktop.
The optional screen comparison requires ffmpeg and an unobstructed test window.
"""

import argparse
import ctypes as c
from ctypes import wintypes as w
from dataclasses import replace
import hashlib
from itertools import groupby
import json
from pathlib import Path
import subprocess
import time
import tkinter as tk

import numpy as np

from live_subtitles import __version__
from live_subtitles.gui.app import GuiRuntime
from live_subtitles.gui.caption_bitmap import CaptionBitmap
from live_subtitles.gui.controller import DemoOverlayController
from live_subtitles.gui.dpi import configure_dpi
from live_subtitles.gui.events import RussianPreview, SubtitleEvent
from live_subtitles.gui.state import SubtitleViewState

ZH = "今天我们研究线性方程的解，先在黑板上画出坐标轴，再比较不同斜率的直线。下一步请观察交点如何随参数变化，并说明方程组什么时候只有一个解。"
RU = "Рассмотрим линейное уравнение и построим график функции на координатной плоскости. "
WIDTH = 480
HEIGHT = 144
SCENES = ("opaque", "outline", "hidden", "resize", "reverse", "invisible")


class Bitmap(c.Structure):
    _fields_ = [
        ("type", w.LONG),
        ("width", w.LONG),
        ("height", w.LONG),
        ("stride", w.LONG),
        ("planes", w.WORD),
        ("bpp", w.WORD),
        ("bits", c.c_void_p),
    ]


def profile(red):
    columns = red.mean(axis=0, dtype=np.float32)
    columns -= columns.mean()
    length = np.linalg.norm(columns)
    return columns / max(length, 1.0)


def check_recording(file, band, samples, composites):
    raw = subprocess.check_output(
        [
            "ffmpeg",
            "-v",
            "error",
            "-i",
            str(file),
            "-f",
            "rawvideo",
            "-pix_fmt",
            "bgr24",
            "-",
        ]
    )
    frames = np.frombuffer(raw, np.uint8).reshape(-1, HEIGHT, WIDTH, 3)
    signatures = np.stack([profile(f[band, :, 2]) for f in frames])
    references = np.stack([s[2] for s in samples])
    correlations = signatures @ references.T
    nearest = correlations.argmax(axis=1)
    scores = correlations.max(axis=1)
    # Equal horizontal offsets can recur in several frames. Restrict comparisons
    # to an unchanged geometry because a deliberate resize changes scroll travel.
    positions = [samples[i][:2] for i, score in zip(nearest, scores) if score >= 0.97]

    # Resolve frames sharing a target offset but showing different text in the other row.
    # Select via a sparse full-colour image, then compare every pixel in the recorded crop.
    def descriptor(image):
        grid = image[1::4, 1::4, :3].astype(np.float32).ravel()
        return grid / max(np.linalg.norm(grid), 1)

    source = np.stack([descriptor(im) for im in composites])
    indices = (np.stack([descriptor(im) for im in frames]) @ source.T).argmax(axis=1)
    errors = [
        int(np.abs(im.astype(np.int16) - composites[i]).max())
        for im, i in zip(frames, indices)
    ]
    repeats = [sum(1 for _ in group) for _, group in groupby(positions)]
    return dict(
        frames=len(frames),
        longest_mid_scroll_hold_frames=max(repeats[1:-1], default=0),
        pixel_matches=sum(e <= 4 for e in errors),
        max_channel_error=max(errors),
        matched=int((scores >= 0.97).sum()),
        blank=sum(int(np.ptp(f[band, :, 2]) < 4) for f in frames),
        reversals=sum(
            a[0] == b[0] and a[1] > b[1] + 1 for a, b in zip(positions, positions[1:])
        ),
        distinct_positions=len(set(positions)),
    )


def run_scene(scene, out, hz, contrast, offscreen):
    backdrop = tk.Tk()
    backdrop.overrideredirect(True)
    x = -16000 if offscreen else 80
    backdrop.geometry(f"1050x340+{x}+80")
    backdrop.configure(background="#406080" if contrast else "#111318")
    backdrop.attributes("-topmost", True)
    backdrop.update()
    root = tk.Toplevel(backdrop)
    transparent = scene in ("outline", "hidden", "invisible")
    state = SubtitleViewState(
        opacity=0.45 if scene == "outline" else 0 if transparent else 1,
        show_russian=scene != "hidden",
        text_opacity=0.6 if transparent else 1,
        text_outline=scene != "opaque",
        toolbar_visible=True,
        position="floating",
    )
    owner_bgr = np.array([24, 19, 17], np.float32)
    backing_bgr = np.array([128, 96, 64], np.float32) if contrast else owner_bgr
    background = np.rint(owner_bgr * state.opacity + backing_bgr * (1 - state.opacity))
    controller = DemoOverlayController()
    tick = time.perf_counter()
    gui = GuiRuntime(root, state, controller, ui_poll_ms=50, clock=lambda: tick)
    root.update()
    root.geometry(f"690x230+{x+30}+110")
    root.update()
    view = gui.overlay.subtitle_view
    long_ru = scene == "reverse"

    def emit(event):
        controller.events.put(event)
        gui._consume_events()

    emit(
        SubtitleEvent(
            1,
            RU * 3 if long_ru else "Первое",
            "初始" if long_ru else ZH,
            1,
            None,
            None,
            time.perf_counter(),
        )
    )
    root.update()
    panel = gui.overlay.settings_panel
    if panel is not None:
        panel.window.geometry("+1250+80")
        root.update()
    view.sync_window()
    row_index = 0 if long_ru else 1
    target_item = view._items[row_index]
    target = next(line for line in view._lines if line.item == target_item)
    pixels = (
        view.effective_russian_font_size
        if long_ru
        else view.effective_chinese_font_size
    ) * float(root.tk.call("tk", "scaling"))
    y = round(target.origin_y + pixels * 0.45)
    band = slice(y, min(HEIGHT, y + 15))
    assert 0 < y < HEIGHT - 5
    assert not view.chinese_overflow and (target.overflow > 100 if long_ru else target.overflow == 0)
    layer = view._layer
    bitmap = layer._bitmap
    gdi = bitmap.gdi
    gdi.GetCurrentObject.argtypes = (w.HDC, w.UINT)
    gdi.GetCurrentObject.restype = w.HANDLE
    gdi.GetObjectW.argtypes = (w.HANDLE, c.c_int, c.POINTER(Bitmap))
    submit = bitmap.user.UpdateLayeredWindow
    samples = []
    composites = []
    dibs = []
    raster_counts = [0, 0]
    draw_line = bitmap._draw_line

    def count_raster(graphics, fmt, spec, offset, anchor):
        raster_counts[int(spec["font"][0] == "Microsoft YaHei UI")] += 1
        return draw_line(graphics, fmt, spec, offset, anchor)

    bitmap._draw_line = count_raster
    hidden_updates = submits_in_updates = updates = 0

    def tap(*args):
        result = submit(*args)
        if result:
            desc = Bitmap()
            assert gdi.GetObjectW(
                gdi.GetCurrentObject(args[4], 7), c.sizeof(desc), c.byref(desc)
            )
            assert desc.bpp == 32 and desc.width >= WIDTH and desc.height >= HEIGHT
            buf = (c.c_ubyte * (desc.stride * desc.height)).from_address(desc.bits)
            full = np.ctypeslib.as_array(buf).reshape(desc.height, desc.stride // 4, 4)
            dib = full[band, :WIDTH]
            crop = full[:HEIGHT, :WIDTH].astype(np.float32)
            opacity = round(layer._opacity * 255) / 255
            composites.append(
                np.rint(
                    crop[:, :, :3] * opacity
                    + background * (1 - crop[:, :, 3:4] * (opacity / 255))
                )
                .clip(0, 255)
                .astype(np.uint8)
            )
            dibs.append(
                (
                    hashlib.sha256(full).digest(),
                    (desc.width, desc.height),
                    layer._specs,
                    layer._offsets,
                )
            )
            # Remove the background contribution before matching glyph positions.
            red = dib[:, :, 2].astype(np.float32) - (background[2] / 255) * dib[:, :, 3]
            samples.append(
                (desc.width, layer._offsets[0 if long_ru or scene == "hidden" else 1], profile(red))
            )
        return result

    bitmap.user.UpdateLayeredWindow = tap
    layer._painted_size = None
    layer._paint(view._size)
    if scene == "invisible":
        gui.overlay.set_text_opacity(0)
        composites.append(np.full_like(composites[0], background))
        root.update()
    file = out / (scene + ".mkv")
    cmd = [
        "ffmpeg",
        "-v",
        "error",
        "-f",
        "gdigrab",
        "-draw_mouse",
        "0",
        "-framerate",
        "60",
        "-offset_x",
        str(view.canvas.winfo_rootx()),
        "-offset_y",
        str(view.canvas.winfo_rooty()),
        "-video_size",
        f"{WIDTH}x{HEIGHT}",
        "-i",
        "desktop",
        "-c:v",
        "ffv1",
        "-threads",
        "2",
        str(file),
    ]
    recorder = None if offscreen else subprocess.Popen(
        cmd, stdin=subprocess.PIPE, creationflags=subprocess.CREATE_NO_WINDOW
    )
    try:
        started = time.perf_counter()
        resized = 0
        while time.perf_counter() - started < 5:
            root.update()
            elapsed = time.perf_counter() - started
            if scene == "resize" and resized < 2 and elapsed > 1.8 + resized * 1.4:
                root.geometry(f"{(790, 720)[resized]}x230+{x+30}+110")
                resized += 1
            if elapsed > 0.5 + updates / hz:
                # Let the normal clock turn any due page first. A preview
                # delivered at the same instant must not cause a second paint.
                tick = time.perf_counter()
                gui._consume_events()
                before = len(samples)
                if long_ru:
                    # Stress the renderer in the other direction while retaining the RU cue.
                    state.reading.current = replace(
                        state.reading.current, chinese_text="译文" + str(updates)
                    )
                    gui.overlay.render()
                else:
                    emit(
                        RussianPreview(
                            " ".join(["Первое"] + ["слово"] * (1 + updates % 16))
                            + f" {updates}",
                            time.perf_counter(),
                        )
                    )
                submits_in_updates += len(samples) - before
                hidden_updates += int(scene == "hidden" and len(samples) != before)
                updates += 1
            time.sleep(0.001)
    finally:
        if recorder is not None:
            recorder.communicate(input=b"q\n", timeout=15)
        bitmap.user.UpdateLayeredWindow = submit
        bitmap._draw_line = draw_line
    wrong_dibs = 0
    reference = CaptionBitmap()
    try:
        for digest, size, specs, offsets in dibs:
            width, height = size
            direct = np.zeros((height, width, 4), np.uint8)
            if hasattr(reference, "_rasterize"):
                for spec, offset in zip(specs, offsets, strict=True):
                    row = np.zeros_like(direct)
                    reference._rasterize(
                        size, c.c_void_p(row.ctypes.data), spec, offset, view.canvas
                    )
                    np.maximum(direct, row, out=direct)
            else:
                reference._draw(
                    size, c.c_void_p(direct.ctypes.data), specs, offsets, view.canvas
                )
            wrong_dibs += int(hashlib.sha256(direct).digest() != digest)
    finally:
        reference.close()
        backdrop.destroy()
    assert recorder is None or recorder.returncode == 0
    assert len(samples) >= (21 if long_ru else 3 if scene == "resize" else 1)
    screen = None if offscreen else check_recording(file, band, samples, composites)
    return dict(
        updates=updates,
        page_turns=controller.metrics.page_turns,
        rasterized_ru_zh=raster_counts,
        wrong_dib_pixels_frames=wrong_dibs,
        submits=len(samples),
        submits_in_updates=submits_in_updates,
        hidden_updates_with_paint=hidden_updates,
        submitted_reversals=sum(
            a[0] == b[0] and a[1] > b[1] + 1 for a, b in zip(samples, samples[1:])
        ),
        submitted_blank=sum(int(np.linalg.norm(s[2]) < 0.9) for s in samples),
        screen=screen,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--offscreen", action="store_true", help="Test native DIBs without screen recording")
    parser.add_argument(
        "--verify",
        action="store_true",
        help="require pixel parity, static Chinese and smooth optional Russian motion",
    )
    parser.add_argument(
        "--contrast", action="store_true", help="use a slate-blue backing window"
    )
    parser.add_argument(
        "--hz", type=int, choices=range(1, 121), metavar="1..120", default=20
    )
    parser.add_argument("--scenes", nargs="+", choices=SCENES, default=SCENES)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=False)
    configure_dpi()
    results = {}
    for scene in args.scenes:
        results[scene] = run_scene(scene, args.out, args.hz, args.contrast, args.offscreen)
        print(scene, results[scene], flush=True)
    (args.out / "audit.json").write_text(
        json.dumps(
            dict(
                version=__version__,
                update_hz=args.hz,
                contrasting_background=args.contrast,
                recorded_screen=not args.offscreen,
                scenes=results,
            ),
            indent=2,
        )
        + "\n",
        "utf8",
    )

    if args.verify:
        for scene, data in results.items():
            screen = data["screen"]
            assert (
                data["wrong_dib_pixels_frames"]
                == data["submitted_reversals"]
                == data["submitted_blank"]
                == 0
            ), scene
            if scene != "reverse":
                assert data["submits_in_updates"] == 0 and data["hidden_updates_with_paint"] == 0, scene
            if scene in ("opaque", "outline", "hidden"):
                assert data["page_turns"] > 0 and data["submits"] == data["page_turns"] + 1, scene
            if scene == "hidden":
                assert data["rasterized_ru_zh"][0] == 0
            if screen is None:
                continue
            assert (
                screen["pixel_matches"] == screen["frames"] and screen["reversals"] == 0
            ), scene
            if scene == "invisible":
                assert (
                    screen["blank"] == screen["frames"]
                    and data["submits_in_updates"] == 0
                ), scene
            else:
                assert screen["matched"] == screen["frames"] and screen["blank"] == 0, (
                    scene
                )
                if scene == "reverse":
                    assert screen["distinct_positions"] > 20, scene
                else:
                    assert screen["distinct_positions"] <= (3 if scene == "resize" else 1), scene
