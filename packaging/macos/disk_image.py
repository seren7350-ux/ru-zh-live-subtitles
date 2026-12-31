"""Create, remount and check the Apple Silicon test image before publishing it."""

from __future__ import annotations

from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from build_app import BUNDLE, EXECUTABLE, VERSION, run
from prepare import digest


def build_dmg(stage: Path, output: Path) -> None:
    if list(stage.iterdir()) != [stage / BUNDLE]:
        raise ValueError("The staging directory must contain exactly the verified application")
    output.mkdir(parents=True)
    image = output / f"RuZhSubtitles-{VERSION}-macOS-arm64.dmg"
    (stage / "Applications").symlink_to("/Applications")
    run("hdiutil", "create", "-volname", "RuZhSubtitles", "-srcfolder", stage, "-format", "UDZO",
        "-imagekey", "zlib-level=4", "-fs", "HFS+", image)
    run("hdiutil", "verify", image)
    with TemporaryDirectory(prefix="rz-check-") as temp:
        mount = Path(temp)
        run("hdiutil", "attach", "-nobrowse", "-readonly", "-mountpoint", mount, image)
        try:
            app = mount / BUNDLE
            run("codesign", "--verify", "--deep", "--strict", app)
            subprocess.run([app / "Contents/MacOS" / EXECUTABLE, "verify-install"], check=True, timeout=120)
        finally:
            run("hdiutil", "detach", mount)
    line = f"{digest(image)}  {image.name}\n"
    (output / "SHA256SUMS.txt").write_text(line, encoding="ascii")
    print(image.stat().st_size, line)


if __name__ == "__main__":
    build_dmg(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve())
