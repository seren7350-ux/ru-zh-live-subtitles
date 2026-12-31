"""Relaunch the AppKit test host without touching either window or the user's profile."""
import json
import os
from pathlib import Path
import subprocess
import sys


def launch(exe: Path, profile: Path) -> list[int]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("RU_ZH_")}
    env.update(RU_ZH_DATA=str(profile), RU_ZH_FRAME_CHECK="1", RU_ZH_SUBTITLES=str(profile / "srt"))
    result = subprocess.run([exe, "live-overlay", "--no-auto-start", "--language", "zh"],
                            env=env, capture_output=True, text=True, check=True, timeout=15)
    print(" ".join(s for s in result.stdout.splitlines() if s.startswith(("screen=", "frame="))), flush=True)
    frame = next(line for line in result.stdout.splitlines() if line.startswith("frame="))
    return json.loads(frame.removeprefix("frame="))


def check(exe: Path, profile: Path) -> None:
    profile.mkdir(parents=True)
    path = profile / "preferences.json"
    first = launch(exe, profile)
    initial = json.loads(path.read_bytes())
    assert initial["preferences"]["main_rect"] == first
    caption = initial["preferences"]["window_rect"]
    assert caption and caption[2] == first[2] and caption[3] == 0
    for _ in range(2):
        assert launch(exe, profile) == first
        saved = json.loads(path.read_bytes())["preferences"]
        assert saved["main_rect"] == first and saved["window_rect"] == caption
    print("Unmoved frame stable across three launches", first)
    # This is the exact kind of snapshot written by the first Mac build.
    initial["preferences"]["main_rect"] = None
    path.write_text(json.dumps(initial), encoding="utf8")
    print("Migrating caption", caption, flush=True)
    migrated = launch(exe, profile)
    assert migrated == first, (migrated, first, caption)
    recovered = json.loads(path.read_bytes())["preferences"]
    assert recovered["main_rect"] == first and recovered["window_rect"] == caption
    print("Recovered missing main frame; caption unchanged")
    initial["preferences"]["window_rect"] = [caption[0], caption[1], 650, 0]
    path.write_text(json.dumps(initial), encoding="utf8")
    custom = launch(exe, profile)
    changed = json.loads(path.read_bytes())["preferences"]
    assert changed["window_rect"] == initial["preferences"]["window_rect"]
    assert custom == changed["main_rect"] == launch(exe, profile)
    path.write_bytes(b"{malformed")
    launch(exe, profile)
    assert path.read_bytes() == b"{malformed"
    print("Preserved independent caption position and corrupt preferences")


if __name__ == "__main__":
    check(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve())
