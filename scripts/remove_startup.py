"""Command-line helper script to remove BatteryWatch Windows startup registration."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services.startup import WindowsStartupManager


def main() -> int:
    mgr = WindowsStartupManager()
    removed = mgr.disable()
    if removed:
        print("Removed BatteryWatch startup entry from HKCU Run key.")
    else:
        print("No BatteryWatch startup entry was present.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
