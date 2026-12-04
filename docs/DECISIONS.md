# Architecture & Implementation Decisions

## DEC-001: Local Git Identity Configuration
- **Date**: 2026-12-04
- **Context**: No global `~/.gitconfig` existed on the machine.
- **Decision**: Configured repository-local `user.name` (`zohai`) and `user.email` (`zohai@batterywatch.local`) inside `.git/config` so commits work without modifying user-wide Git settings.
- **Reversibility**: Trivial (`git config --local user.name` / `user.email`).

## DEC-002: Python 3.15.2 Stack Verification
- **Date**: 2026-12-04
- **Context**: The machine has `Python 3.15.2` installed (no Python 3.10/3.11 on PATH). `BatteryWatch_SPEC.md` section 11 recommends Python 3.10/3.11 as a safe choice, with PySide6, pyqtgraph, pandas, openpyxl, pywin32, WMI, pytest, pytest-qt, and PyInstaller.
- **Decision**: Dry-run `pip install` confirmed wheels are available for Python 3.15.2 (`PySide6-6.12.1`, `pyqtgraph-0.14.0`, `pandas-3.1.2`, `openpyxl-3.1.5`, `pywin32-312`, `WMI-1.5.1`, `pytest-9.2.0`, `pytest-qt-4.5.0`, `pyinstaller-6.22.3`). Proceed with Python 3.15.2 unless any runtime incompatibility appears during Phase 1/5/8.
- **Reversibility**: Moderate (virtual environment can be recreated with another Python version if needed).
