"""Windows classroom replay through the Tk overlay, its spawned worker and the native text layer.

The recorded device replaces PortAudio. The CLI maps real windows on a private Win32
desktop. To test an old release, use its matching harness revision.
"""
import argparse
import ctypes
from ctypes import wintypes
from dataclasses import asdict
import hashlib
import json
import os
from pathlib import Path
import time
import uuid

import live_subtitles
from live_subtitles.caption_options import CaptionOptions, LAYOUTS
from live_subtitles.gui.reading import MIN_HOLD
from check_classroom_release import archive_matches
from live_subtitles.diagnostic_logging import configure_diagnostic_logging
from live_subtitles.fault_diagnostics import close_fault_diagnostics, enable_fault_diagnostics
from live_subtitles.gui import app, process_controller
from live_subtitles.gui.events import ListeningEvent, RussianConfirmed, SubtitleEvent
from live_subtitles.gui.win32 import bind
from live_subtitles.realtime.vad_model import SileroOnnxVad
from replay_lecture import RecordedInput, read_lecture
from soak_audio import working_set_mib


def _isolate_cli_desktop():
    # The overlay fits its first mapped window into the monitor work area, even
    # if given a negative X coordinate. Never switch the user's input desktop.
    user = ctypes.WinDLL("user32", use_last_error=True)
    create = bind(user, "CreateDesktopW", wintypes.HANDLE, wintypes.LPCWSTR, wintypes.LPCWSTR,
                  ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p)
    attach = bind(user, "SetThreadDesktop", wintypes.BOOL, wintypes.HANDLE)
    # Read/write objects, create windows and menus, enumerate. No switch permission.
    desktop = create("RuZhReplay" + uuid.uuid4().hex, None, None, 0, 0x00C7, None)
    if not desktop or not attach(desktop):
        raise ctypes.WinError(ctypes.get_last_error())
    # The dedicated CLI thread uses this handle through Tk shutdown. Windows
    # releases it at process exit. Do not redirect a caller importing main().


def recorded_session(config, on_result, on_listening, emit):
    recording = Path(os.environ["RU_ZH_TEST_LECTURE"])
    if recording.suffix.lower() == ".wav":
        import soundfile as sf
        pcm, rate = sf.read(recording, dtype="float32")
        if rate != 16000 or pcm.ndim != 1:
            raise ValueError("Replay requires mono 16 kHz audio.")
    else:
        pcm, _ = read_lecture(recording, "zaliznyak")
    seconds = int(os.environ["RU_ZH_TEST_SECONDS"])
    stall_after = int(os.environ.get("RU_ZH_TEST_STALL_AFTER", 0))
    sample_count = (stall_after or seconds) * 16000
    if sample_count > len(pcm) and recording.suffix.lower() != ".wav":
        import numpy as np
        math_audio, _ = read_lecture(Path(os.environ["RU_ZH_TEST_LECTURE"]), "savvateev")
        pcm = np.concatenate((pcm, math_audio))
    source = RecordedInput(pcm, total_samples=sample_count)
    session = process_controller._build_session(config, on_result, on_listening, emit)
    if stage_path := os.environ.get("RU_ZH_TEST_STAGES"):
        on_result = trace_stages(session.processor, on_result, Path(stage_path))
        session.processor.on_result = on_result
    kill_after = int(os.environ.get("RU_ZH_TEST_KILL_AFTER", 0))
    if kill_after:
        def kill_between_cues(result):
            on_result(result)
            if result.index == kill_after:
                child = session.pipeline.translator.server.child
                child.kill()
                child.wait(timeout=10)

        session.processor.on_result = kill_between_cues
    session.vad_session._sd = source
    session.vad_session.vad = SileroOnnxVad(Path(os.environ["RU_ZH_TEST_VAD"]))

    last_block_at = None

    def poll(interval):
        nonlocal last_block_at
        if stall_after:
            time.sleep(interval)
            if source.finished.is_set():
                if last_block_at is None:
                    last_block_at = time.monotonic()
                elif time.monotonic() - last_block_at >= seconds - stall_after:
                    session.request_stop("observer stopped stalled input")
        elif source.finished.wait(interval):
            session.request_stop("end of recorded lecture")

    session.vad_session._sleeper = poll
    return session


def trace_stages(processor, deliver, path):
    """Measure confirmed work separately from inference that overlapped speech.

    The worker calls this once per result. Never persist prompts or text here.
    Record after dispatch so that writing the trace cannot delay that delivery.
    """
    previous_hits = 0

    def observe(result):
        nonlocal previous_hits
        deliver(result)
        hits = processor._hits
        clause = getattr(result, "first_clause_at", None)
        row = dict(index=result.index, succeeded=result.succeeded,
                   start=result.start_seconds, end=result.end_seconds,
                   confirm=result.russian_latency_seconds, queue=result.queue_wait_seconds,
                   processing=result.processing_seconds, inference=result.translation_seconds,
                   end_to_ready=result.chinese_latency_seconds, asr=result.asr_seconds,
                   predicted=hits > previous_hits,
                   end_to_clause=None if clause is None else clause - result.segment_end_at,
                   clause_matches=getattr(result, "clause_matches", None))
        previous_hits = hits
        with path.open("a", encoding="utf-8") as stream:
            print(json.dumps(row, allow_nan=False), file=stream)

    return observe


def recorded_worker(config, transport, stop):
    process_controller._live_process_main(config, transport, stop, recorded_session)


def main(argv=None, *, on_listening=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("recording", type=Path, help="Pinned lecture parquet or mono 16 kHz WAV")
    parser.add_argument("vad", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--seconds", type=int, default=1320)
    parser.add_argument("--layout", choices=LAYOUTS, default="double")
    parser.add_argument("--show-russian", action="store_true")
    parser.add_argument("--smart-segments", action=argparse.BooleanOptionalAction, default=True)
    parser.add_argument("--pretranslate", action=argparse.BooleanOptionalAction, default=True)
    parser.add_argument("--width", type=int, default=760)
    parser.add_argument("--height", type=int, default=260)
    parser.add_argument("--stall-after", type=int, help="Stop delivering audio at this second, leaving the device open.")
    parser.add_argument("--kill-after", type=int, help="Kill the local translation server after this many completed cues.")
    parser.add_argument("--resources", action="store_true", help="Sample process-tree CPU and memory (requires psutil)")
    parser.add_argument("--stages", action="store_true", help="Record worker timings without subtitle text")
    parser.add_argument("--dpi", type=int, help="Pin Tk points to this nominal DPI for paired layout tests")
    args = parser.parse_args(argv)
    if not 1 <= args.seconds <= 86400:
        parser.error("Select a positive whole number of seconds up to one day.")
    if args.dpi is not None and not 48 <= args.dpi <= 768:
        parser.error("Select a DPI between 48 and 768.")
    if args.stall_after is not None and not 0 < args.stall_after < args.seconds:
        parser.error("Select a stall time strictly inside the observation window.")
    if args.kill_after is not None and (args.kill_after <= 0 or args.stall_after is not None):
        parser.error("Use one positive fault injection at a time.")
    if __name__ == "__main__":
        _isolate_cli_desktop()
    wav_sha256 = None
    if args.recording.suffix.lower() == ".wav":
        with args.recording.open("rb") as audio:
            wav_sha256 = hashlib.file_digest(audio, "sha256").hexdigest()
    args.out.mkdir(parents=True, exist_ok=False)
    os.environ["RU_ZH_TEST_STAGES"] = str((args.out / "stages.jsonl").resolve()) if args.stages else ""
    os.environ["RU_ZH_TEST_LECTURE"] = str(args.recording.resolve(strict=True))
    os.environ["RU_ZH_TEST_VAD"] = str(args.vad.resolve(strict=True))
    os.environ["RU_ZH_TEST_SECONDS"] = str(args.seconds)
    os.environ["RU_ZH_TEST_STALL_AFTER"] = str(args.stall_after or 0)
    os.environ["RU_ZH_TEST_KILL_AFTER"] = str(args.kill_after or 0)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    gui = ctypes.WinDLL("user32", use_last_error=True).GetGuiResources
    gui.argtypes, gui.restype = [wintypes.HANDLE, wintypes.DWORD], wintypes.DWORD
    started = time.perf_counter()
    samples = []
    original = app.GuiRuntime.run
    expected_input_failure = False

    def run(runtime, *, auto_start):
        nonlocal expected_input_failure
        runtime.controller.process_target = recorded_worker
        runtime.srt_directory = args.out
        runtime.microphone_selector = None
        runtime.model_assets = None
        runtime.preferences = None
        runtime.root.geometry(f"{args.width}x{args.height}+-16000+120")
        runtime.state.captions = CaptionOptions(args.layout, args.smart_segments, args.pretranslate)
        runtime.state.show_russian = args.show_russian
        runtime.overlay.render()
        listening = None
        timing = {}
        changes = []
        prefixes = {}
        pages = []
        page_layouts = []
        shown_pages = {}
        aligned_cues = set()
        alignment_errors = set()
        archive_text = {}
        source_text = {}
        expected_source, expected_bilingual = [], []
        closed_at = None
        backends = []
        last_line = (0, "")
        last_cpu = {}
        replay_cpu = {}
        peak_rss_by_pid = {}
        peak_private_by_pid = {}
        peak_rss = peak_private = 0
        if args.resources:
            import psutil
            parent = psutil.Process()

        def sample_resources():
            nonlocal peak_rss, peak_private
            rss = private = 0
            for proc in [parent, *parent.children(recursive=True)]:
                try:
                    times = proc.cpu_times()
                    mem = proc.memory_info()
                except psutil.NoSuchProcess:
                    continue
                cpu = times.user + times.system
                if listening is not None:
                    replay_cpu[proc.pid] = replay_cpu.get(proc.pid, 0.) + cpu - last_cpu.get(proc.pid, cpu)
                last_cpu[proc.pid] = cpu
                peak_rss_by_pid[proc.pid] = max(peak_rss_by_pid.get(proc.pid, 0), mem.rss / 2**20)
                peak_private_by_pid[proc.pid] = max(peak_private_by_pid.get(proc.pid, 0), mem.private / 2**20)
                rss += mem.rss
                private += mem.private
            peak_rss = max(peak_rss, rss)
            peak_private = max(peak_private, private)
        consume = runtime._consume_event
        render = runtime.overlay.renderer.render_captions

        def consume_event(event):
            nonlocal listening
            if isinstance(event, ListeningEvent):
                if args.resources:
                    sample_resources()
                listening = event.created_at
            elif isinstance(event, (RussianConfirmed, SubtitleEvent)):
                row = timing.setdefault(event.index, {})
                row.update(start=event.start_seconds, end=event.end_seconds)
                if listening is not None:
                    key = "confirmed_ready" if isinstance(event, RussianConfirmed) else "translated_ready"
                    row[key] = event.created_at - listening
                cue = event.index, event.start_seconds, event.end_seconds
                if isinstance(event, SubtitleEvent):
                    expected_bilingual.append((*cue, event.russian_text, event.chinese_text))
                    archive_text[event.index] = " ".join(event.chinese_text.split())
                else:
                    expected_source.append((*cue, event.text))
                    source_text[event.index] = " ".join(event.text.split())
            result = consume(event)
            if on_listening is not None and isinstance(event, ListeningEvent):
                on_listening(runtime)
            return result

        def render_overlay(state):
            nonlocal last_line
            render(state)
            if listening is None:
                return
            now = time.perf_counter() - listening
            view = runtime.overlay.renderer.subtitle_view
            source, translation = view.rendered_ids
            if source and view._texts[0]:
                key = "preview" if state.preview and not translation else "source"
                timing.setdefault(source, {}).setdefault(key, now)
            leading = getattr(state.reading, "leading", None)
            paced = getattr(view, "growing", False)
            line = view.page_text if paced else view._texts[1]
            paired = leading or state.reading.current
            if translation:
                aligned_cues.add(translation)
                original_text = source_text.get(translation)
                if (source != (translation if state.show_russian else 0) or paired is None
                        or " ".join(paired.russian_text.split()) != original_text
                        or view._texts[0] != (original_text if state.show_russian else "")
                        or view._texts[1] != (" ".join(leading.chinese_text.split())
                                              if leading else archive_text.get(translation))):
                    alignment_errors.add(translation)
            if leading or paced:
                if (not translation or paired is None or translation != paired.index or not line or view.page_count != 1
                        or view.page_text != line or view._rows[1] is None or view.chinese_overflow
                        or prefixes.setdefault(translation, line) != line):
                    alignment_errors.add(translation)
                timing.setdefault(translation, {}).setdefault("clause", now)
            elif translation and view.page_count:
                # A resize can change capacity long after the first frame.
                # Include reflows of the same page without counting a new paint.
                layout = dict(tk_dpi=round(view.canvas.winfo_fpixels("1i"), 2),
                              canvas_px=list(view._size), chinese_pt=view.effective_chinese_font_size,
                              rows=state.captions.layout, show_russian=state.show_russian)
                if not page_layouts or page_layouts[-1]["layout"] != layout:
                    page_layouts.append(dict(at=now, cue=translation, layout=layout))
                key = (translation, view.page_index)
                if key not in shown_pages:
                    shown_pages[key] = "".join(text for i, text in enumerate(view._visible[1:], 1)
                                               if view._rows[i] is not None)
                    pages.append(dict(at=now, cue=translation, page=view.page_index + 1,
                                      count=view.page_count, chars=len(view.page_text), rows=len(view.page_lines),
                                      moving=view.chinese_overflow))
            if (translation, line) != last_line:
                row_view = view._rows[1]
                changes.append(dict(at=now, cue=translation, chars=len(line), provisional=line != archive_text.get(translation, ""),
                                    clause=bool(leading or paced), paced=paced,
                                    x=row_view.origin_x if row_view else None,
                                    y=row_view.origin_y if row_view else None,
                                    overflow=row_view.overflow if row_view else 0))
                last_line = translation, line
            if not (leading or paced) and translation and line and view.page_count and view._rows[1] is not None:
                timing.setdefault(translation, {}).setdefault("translation", now)

        runtime._consume_event = consume_event
        runtime.overlay.renderer.render_captions = render_overlay

        def observe():
            nonlocal closed_at
            status = runtime.state.translation_runtime
            button = runtime.overlay.runtime_button
            current = {
                "device": status.device if status else None,
                "gpu_layers": status.layers if status else 0,
                "badge": button.cget("text") if button.winfo_manager() else None,
                "reason": status.reason.value if status and status.reason else None,
            }
            if not backends or backends[-1] != current:
                backends.append(current)
            if args.resources:
                sample_resources()
            controller = runtime.controller
            elapsed = time.perf_counter() - started
            process = controller._process
            child_rss = None
            if process is not None and process.is_alive():
                child_rss = working_set_mib(process.sentinel)
            handles = wintypes.DWORD()
            kernel.GetProcessHandleCount(wintypes.HANDLE(-1), ctypes.byref(handles))
            samples.append({
                "seconds": round(elapsed, 2),
                "gui_mib": working_set_mib(),
                "worker_mib": child_rss,
                "gdi": gui(-1, 0),
                "user": gui(-1, 1),
                "handles": handles.value,
            })
            # The worker can finish while archived translations are still waiting to be shown.
            view = runtime.overlay.subtitle_view
            queue = runtime.state.reading
            drained = (controller.last_exitcode is not None and not queue.pending
                       and not view.has_next_page and not getattr(view, "growing", False)
                       and (not queue.current or time.perf_counter() - queue.started >= MIN_HOLD))
            if drained or elapsed > args.seconds + 240:
                if listening is not None:
                    closed_at = time.perf_counter() - listening
                runtime.close()
            else:
                runtime.root.after(250 if args.resources else 5000, observe)

        runtime.root.after(1000, observe)
        code = original(runtime, auto_start=auto_start)
        controller = runtime.controller
        result = controller.last_result
        joined = {}
        for (index, _), text in shown_pages.items():
            joined[index] = joined.get(index, "") + text
        incomplete = sorted(index for index, text in joined.items() if text != archive_text.get(index))
        for row in changes:
            if row["clause"]:
                index = row["cue"]
                prefix = prefixes.get(index)
                row["matches_final"] = bool(prefix and archive_text.get(index, "").startswith(prefix)
                                            and shown_pages.get((index, 0), "").startswith(prefix))
        source_ok, source_count = archive_matches(args.out / "russian", expected_source)
        bilingual_ok, bilingual_count = archive_matches(args.out, expected_bilingual)
        archive_complete = source_ok and bilingual_ok
        skipped = sorted(index for index in archive_text if "translation" not in timing[index])
        data = {
            "version": live_subtitles.__version__,
            "elapsed": time.perf_counter() - started,
            "exitcode": controller.last_exitcode,
            "gui_exit": code,
            "resources": samples,
            "gui": asdict(controller.metrics.snapshot()),
            "seconds": args.seconds,
            "stall_after": args.stall_after,
            "kill_after": args.kill_after,
            "display_seconds_since_listening": timing,
            "chinese_paints": changes,
            "caption_options": asdict(runtime.state.captions),
            "show_russian": runtime.state.show_russian,
            "closed_at": closed_at,
            "min_hold": MIN_HOLD,
            "viewport": [args.width, args.height],
            "wav_sha256": wav_sha256,
            "first_page_layout": page_layouts[0]["layout"] if page_layouts else None,
            "page_layouts": page_layouts,
            "page_paints": pages,
            "display_audit": dict(skipped=skipped, partial_pages=incomplete,
                                  archive_complete=archive_complete,
                                  source_matches=source_ok, bilingual_matches=bilingual_ok,
                                  archived_sources=source_count, archived_count=bilingual_count,
                                  skipped_fraction=len(skipped)/max(1, len(archive_text)),
                                  alignment_checked=len(aligned_cues),
                                  alignment_mismatches=sorted(alignment_errors)),
            "translation_backends": backends,
            "withdrawn_preview_count": sum(a["provisional"] and a["cue"] != b["cue"]
                                           for a, b in zip(changes, changes[1:])),
        }
        if controller.last_summary is not None:
            data["translation_model_loads"] = controller.last_summary.translation_model_load_count
            data["translation_device"] = controller.last_summary.translation_device
        if args.resources:
            data.update(replay_tree_cpu_seconds=sum(replay_cpu.values()),
                        cpu_seconds_by_pid=replay_cpu, peak_rss_mib_by_pid=peak_rss_by_pid,
                        peak_private_mib_by_pid=peak_private_by_pid,
                        peak_tree_rss_mib=peak_rss / 2**20, peak_tree_private_mib=peak_private / 2**20)
        if result is not None:
            data.update(
                capture=asdict(result.vad.metrics),
                subtitles=asdict(result.subtitle_metrics),
                errors=result.errors,
                stop_reason=result.vad.stop_reason,
            )
        with (args.out / "report.json").open("x", encoding="utf8") as output:
            json.dump(data, output, ensure_ascii=False, indent=2)
        if args.stall_after is not None:
            if result is not None and controller.last_exitcode == 0:
                expected_input_failure = (
                    result.vad.stop_reason == "microphone stopped delivering audio"
                    and code == 2 and len(result.errors) == 1
                    and result.errors[0].startswith("No microphone audio blocks")
                )
                if expected_input_failure or (result.vad.stop_reason == "observer stopped stalled input"
                                              and not result.errors and code == 0):
                    return code
            return 1
        if result is None:
            return 1
        capture, mt = result.vad.metrics, result.subtitle_metrics
        expected_blocks = (args.seconds * 16000 + 511) // 512
        completed = (
            result.vad.stop_reason == "end of recorded lecture" and not result.errors
            and controller.last_exitcode == 0 and capture.worker_exited and mt.worker_exited
            and capture.microphone_closed and capture.captured_blocks == capture.processed_blocks == expected_blocks
            and capture.dropped_blocks == capture.sequence_gaps == mt.failed_segments == mt.skipped_segments == 0
            and controller.metrics.preview_updates > 0
            and archive_complete and source_count == bilingual_count and not alignment_errors and not incomplete and not skipped
            and all(p["matches_final"] for p in changes if p["clause"])
            and aligned_cues == set(archive_text)
            and controller.metrics.confirmed_sources == controller.metrics.displayed_subtitles
            == capture.detected_segments == mt.successful_segments > 0
        )
        if args.kill_after is not None:
            completed = (completed and mt.successful_segments > args.kill_after
                         and data.get("translation_model_loads") == 2)
        return code or int(not completed)

    app.GuiRuntime.run = run
    commands = argparse.ArgumentParser()
    app.add_gui_subcommands(commands.add_subparsers(dest="command", required=True))
    opts = commands.parse_args(["live-overlay", "--no-topmost"])
    configure_diagnostic_logging()
    enable_fault_diagnostics("gui")
    try:
        if args.dpi is None:
            exit_code = app._live_overlay(opts)
        else:
            import tkinter as tk
            from unittest.mock import patch
            initialize = tk.Tk.__init__

            def pin_scaling(root, *a, **kwargs):
                initialize(root, *a, **kwargs)
                root.tk.call("tk", "scaling", args.dpi / 72)

            with patch.object(tk.Tk, "__init__", pin_scaling):
                exit_code = app._live_overlay(opts)
        # The app deliberately reports an input failure even after clean GUI shutdown.
        return 0 if expected_input_failure and exit_code == 2 else exit_code
    finally:
        app.GuiRuntime.run = original
        close_fault_diagnostics()


if __name__ == "__main__":
    raise SystemExit(main())
