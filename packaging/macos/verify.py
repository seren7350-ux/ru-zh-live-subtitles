"""Exercise an ad-hoc signed bundle with local Russian speech and no microphone."""

from __future__ import annotations

import argparse
import ctypes
import json
import os
from pathlib import Path
import plistlib
import re
import subprocess
import time
import wave

from build_app import EXECUTABLE, VERSION, run


def make_recording(work: Path) -> Path:
    """The synthetic waveform is a temporary CI input, never a shipped asset."""
    text = "Сегодня мы изучим линейные операторы. Один, два, три. Это очень важная теорема."
    wav = work / "speech.wav"
    voices = run("say", "-v", "?")
    russian = next((r.split("ru_RU")[0].strip() for r in voices.splitlines() if "ru_RU" in r), None)
    if russian:
        source = work / "voice.aiff"
        run("say", "-v", russian, "-o", source, text)
        run("afconvert", "-f", "WAVE", "-d", "LEI16@16000", "-c", "1", source, wav)
    else:
        # Only used on hosted runners without a Russian voice.
        run("brew", "install", "espeak-ng")
        source = work / "voice.wav"
        run("espeak-ng", "-v", "ru", "-s", "137", "-w", source, text)
        run("afconvert", "-f", "WAVE", "-d", "LEI16@16000", "-c", "1", source, wav)
    with wave.open(str(wav), "rb") as audio:
        assert audio.getnchannels() == 1 and audio.getframerate() == 16_000
        assert audio.getsampwidth() == 2 and audio.getnframes() > 32_000
    return wav


def replay(exe: Path, wav: Path, work: Path) -> None:
    """Run the actual GUI, session worker, llama-server and both SRT writers."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("RU_ZH_")}
    profile = work / "isolated user"
    subtitles = work / "课堂字幕"
    env.update(RU_ZH_DATA=str(profile), RU_ZH_SUBTITLES=str(subtitles))
    log = profile / "logs/application.log"
    args = [exe, "live-overlay", "--auto-start", "--replay", wav, "--show-russian",
            "--text-outline", "--language", "ru", "--translation-device", "cpu"]
    with subprocess.Popen(args, cwd=work, env=env) as desktop:
        try:
            end = time.monotonic() + 180
            while time.monotonic() < end:
                text = log.read_text("utf8") if log.exists() else ""
                if "Subtitle session stopped" in text:
                    break
                if desktop.poll() is not None or "Worker error" in text:
                    raise RuntimeError(f"Desktop replay failed: {text[-1200:]}")
                time.sleep(.3)
            else:
                raise TimeoutError("Waiting for replay to finish")
            assert "Translation finished" in text and "failed: 0, skipped: 0" in text
            files = list(subtitles.glob("*.srt"))
            assert len(files) == 1
            translated = files[0].read_text("utf8")
            source = (subtitles / "russian" / files[0].name).read_text("utf8")
            assert re.search("[А-Яа-яЁё]", source) and re.search("[一-鿿]", translated)
            assert translated.count(" --> ") == source.count(" --> ") > 0
            assert not (profile / "preferences.json").exists()
            print(f"Desktop wrote {source.count(' --> ')} aligned cues", flush=True)
        finally:
            desktop.terminate()
            try:
                desktop.wait(timeout=18)
            except subprocess.TimeoutExpired:
                desktop.kill()
                raise
    assert desktop.returncode == 0
    assert "Rust desktop exited" in log.read_text("utf8")


def verify(app: Path, work: Path) -> None:
    work.mkdir(parents=True)
    contents = app / "Contents"
    exe = contents / "MacOS" / EXECUTABLE
    info = plistlib.loads((contents / "Info.plist").read_bytes())
    assert info["CFBundleShortVersionString"] == VERSION and info["NSMicrophoneUsageDescription"]
    run("codesign", "--verify", "--strict", "--deep", app)
    port = ctypes.CDLL(str(contents / "Frameworks/libportaudio.dylib"))
    assert port.Pa_Initialize() == 0
    try:
        # Enumeration only. CI runners usually have no audio input.
        count = port.Pa_GetDeviceCount()
        assert count >= 0
        print("PortAudio device count", count, flush=True)
    finally:
        port.Pa_Terminate()
    wav = make_recording(work)
    for mode in ("auto", "cpu"):
        result = work / f"{mode}.json"
        env = {k: v for k, v in os.environ.items() if not k.startswith("RU_ZH_")}
        env["RU_ZH_TRANSLATION_DEVICE"] = mode
        env["RU_ZH_DATA"] = str(work / "profile")
        # A different working directory catches accidental references to local builds.
        subprocess.run([exe, "verify-install", "--audio", wav, "--report", result],
                       env=env, cwd=work, check=True, timeout=240)
        report = json.loads(result.read_bytes())
        print(json.dumps(report, ensure_ascii=False), flush=True)
        assert report["ready"] and report["version"] == VERSION and not report["missing"]
        assert any(re.search("[А-Яа-яЁё]", row["ru"]) and re.search("[一-鿿]", row["zh"])
                   for row in report["subtitles"])
        if mode == "cpu":
            assert report["translation"]["device"] == "cpu"
    replay(exe, wav, work)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--app", type=Path, required=True)
    parser.add_argument("--work", type=Path, required=True)
    args = parser.parse_args()
    verify(args.app.resolve(), args.work.resolve())
