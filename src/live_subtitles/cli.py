"""Launch the local subtitle overlay or verify an installed offline pipeline."""
import argparse
import json
import os
import sys
import wave
from contextlib import nullcontext
from pathlib import Path

from . import __version__
from .diagnostic_logging import (
    NullTextStream, configure_diagnostic_logging, diagnostic_logger, launcher_error_logger,
)


def _check_recording(stream):
    if (stream.getnchannels(), stream.getsampwidth(), stream.getframerate()) != (1, 2, 16000):
        raise ValueError("Verification audio must be 16 kHz mono PCM16 WAV.")
    frames = stream.getnframes()
    if not frames:
        raise ValueError("Verification WAV is empty.")
    # A partial copy can contain a valid header and even recognizable speech.
    # Check its declared end before hashing the assets or loading models.
    stream.setpos(frames - 1)
    if len(stream.readframes(1)) != 2:
        raise ValueError("Verification WAV data ended unexpectedly.")
    stream.rewind()


def _verify_audio(directory, stream, result, *, verified_assets=None):
    from .pipeline.unified import UnifiedPipeline
    from .realtime.vad_model import SileroOnnxVad
    import numpy as np

    pipeline = UnifiedPipeline(directory)
    try:
        pipeline.prepare(verified_assets=verified_assets)
        vad = SileroOnnxVad(directory / "vad" / "silero_vad.onnx")
        vad.prepare()
        segmenter = pipeline.segmenter()
        rows = []

        def publish(items):
            for segment in items:
                translation, _ = pipeline.translate_text(segment.russian_text)
                rows.append({"start": segment.start_sample/16000, "end": segment.end_sample/16000,
                             "ru": segment.russian_text, "zh": translation})

        offset = 0
        while pcm := stream.readframes(512):
            block = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768
            valid = len(block)
            if valid < 512:
                block = np.pad(block, (0, 512-valid))
            publish(segmenter.process(block, vad.speech_probability(block), offset/16000,
                                      valid_samples=valid))
            offset += valid
        if offset != stream.getnframes():
            raise ValueError("Verification WAV data ended unexpectedly.")
        publish(segmenter.flush())
        result.update(subtitles=rows, ready=bool(rows), empty_transcripts=segmenter.empty_transcripts)
        if pipeline.translator and (runtime := pipeline.translator.runtime):
            result["translation"] = {
                "device": runtime.device, "name": runtime.name,
                "gpu_layers": runtime.layers, "total_layers": runtime.total_layers,
                "reason": runtime.reason.value if runtime.reason else None,
            }
    finally:
        pipeline.close()


def verify_install(args):
    from .installed_assets import InstalledAssets

    if args.report and args.report.exists():
        raise ValueError("Verification report already exists. Choose a new file.")
    if args.report and not args.report.parent.is_dir():
        raise ValueError("Verification report directory does not exist.")
    assets = InstalledAssets()
    try:
        with wave.open(str(args.audio), "rb") if args.audio else nullcontext() as stream:
            if stream is not None:
                _check_recording(stream)
            report = assets.refresh(verify=True)
            result = {"version": __version__, "ready": report.ready,
                      "missing": [row.model_id for row in report.missing_models]}
            if report.ready and stream is not None:
                _verify_audio(assets.directory, stream, result, verified_assets=report)
    except (wave.Error, EOFError) as exc:
        raise ValueError("Unable to read verification WAV.") from exc
    payload = json.dumps(result, ensure_ascii=False, indent=2)
    if args.report:
        with args.report.open("x", encoding="utf8") as target:
            target.write(payload + "\n")
    else:
        print(payload)
    return 0 if result["ready"] else 2


def build_parser():
    from .gui.app import add_gui_subcommands
    parser = argparse.ArgumentParser(prog="live-subtitles", allow_abbrev=False)
    parser.add_argument("--version", action="version", version=__version__)
    commands = parser.add_subparsers(dest="command", required=True)
    add_gui_subcommands(commands)
    verify = commands.add_parser("verify-install", allow_abbrev=False,
                                 help="verify bundled assets and optionally transcribe a local WAV")
    verify.add_argument("--audio", type=Path)
    verify.add_argument("--report", type=Path)
    verify.set_defaults(handler=verify_install)
    return parser


def main(argv=None):
    options = list(sys.argv[1:] if argv is None else argv)
    args = build_parser().parse_args(options or ["live-overlay"])
    args.explicit_options = {token.split("=", 1)[0].removeprefix("--").removeprefix("no-").replace("-", "_")
                             for token in options if token.startswith("--")}
    if "background_opacity" in args.explicit_options:
        args.explicit_options.add("opacity")
    lease = None
    error_logger = launcher_error_logger if isinstance(sys.stderr, NullTextStream) else diagnostic_logger
    from .fault_diagnostics import enable_fault_diagnostics, close_fault_diagnostics
    try:
        if args.command in {"live-overlay", "overlay-demo"}:
            from .gui.single_instance import acquire_instance
            namespace = args.command
            if data := os.environ.get("RU_ZH_DATA"):
                namespace += ":" + os.path.normcase(os.path.abspath(data))
            lease = acquire_instance(name=namespace)
            if not lease.primary:
                return 0
            args.instance_lease = lease
            if args.command == "overlay-demo":
                configure_diagnostic_logging(filename="demo.log")
            else:
                configure_diagnostic_logging()
            enable_fault_diagnostics("gui")
        return int(args.handler(args))
    except KeyboardInterrupt:
        return 130
    except ValueError as exc:
        error_logger().exception("Command failed; command=%s", args.command)
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:
        error_logger().exception("Unexpected command failure; command=%s", args.command)
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    finally:
        close_fault_diagnostics()
        if lease is not None:
            lease.close()
