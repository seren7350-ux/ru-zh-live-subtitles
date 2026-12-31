"""Check code integrity separately from macOS distribution policy. Read-only."""
from __future__ import annotations

import argparse
from dataclasses import dataclass
from pathlib import Path
import re
import subprocess
import sys


@dataclass(frozen=True)
class Assessment:
    adhoc: bool
    developer_id: bool
    team: bool
    hardened: bool
    timestamp: bool
    gatekeeper: int
    notarized: bool

    @property
    def distributable(self) -> bool:
        return (not self.adhoc and self.developer_id and self.team and self.hardened
                and self.timestamp and self.gatekeeper == 0 and self.notarized)


def classify(signature: str, code: int, policy: str) -> Assessment:
    team = re.search(r"^TeamIdentifier=([A-Z0-9]{10})$", signature, re.M)
    return Assessment(
        adhoc="Signature=adhoc" in signature or "(adhoc)" in signature,
        developer_id=bool(re.search(r"^Authority=Developer ID Application:", signature, re.M)),
        team=team is not None,
        hardened=bool(re.search(r"flags=0x\w+\([^)]*\bruntime\b", signature)),
        timestamp=bool(re.search(r"^Timestamp=.+$", signature, re.M)),
        gatekeeper=code,
        notarized=bool(re.search(r"^source=Notarized Developer ID\s*$", policy, re.M)),
    )


def probe(*args: str) -> tuple[int, str]:
    result = subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            text=True, errors="replace", timeout=120)
    return result.returncode, result.stdout


def assess(app: Path) -> Assessment:
    """Inspect the bundle without launching it or changing security policy."""
    if sys.platform != "darwin" or not (app / "Contents/Info.plist").is_file():
        raise ValueError("Run on macOS with a built .app bundle")
    code, details = probe("/usr/bin/codesign", "--verify", "--strict", "--deep", str(app))
    if code:
        raise ValueError(f"Signature integrity check failed ({code}): {details.strip()}")
    code, signature = probe("/usr/bin/codesign", "--display", "--verbose=4", str(app))
    if code:
        raise ValueError(f"Cannot inspect signing identity ({code})")
    code, policy = probe("/usr/sbin/spctl", "--assess", "--type", "execute", "--verbose=4", str(app))
    result = classify(signature, code, policy)
    print(f"Code integrity: verified; ad hoc: {result.adhoc}; Developer ID: {result.developer_id}; "
          f"team: {result.team}; hardened runtime: {result.hardened}; timestamp: {result.timestamp}")
    print(f"Gatekeeper exit: {code}; notarization confirmed: {result.notarized}", flush=True)
    if not result.distributable:
        print("LOCAL BUILD ONLY. Downloaded copies may be blocked by Gatekeeper.", flush=True)
    else:
        print("Developer ID and notarized Gatekeeper assessment passed.", flush=True)
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("app", type=Path)
    parser.add_argument("--require-distribution", action="store_true",
                        help="Fail unless Developer ID, notarization and Gatekeeper checks pass")
    args = parser.parse_args()
    try:
        result = assess(args.app.resolve(strict=True))
    except (ValueError, OSError, subprocess.TimeoutExpired) as exc:
        print(exc, file=sys.stderr)
        return 2
    if args.require_distribution and not result.distributable:
        return 3
    return 0


if __name__ == "__main__":
    sys.exit(main())
