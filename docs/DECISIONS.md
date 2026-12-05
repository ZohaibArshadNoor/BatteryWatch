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

## DEC-003: Primary Telemetry Interface Selection (IOCTL + GetSystemPowerStatus)
- **Date**: 2026-12-04
- **Context**: Phase 0 probing on the Dell XPS 15 7590 showed that `root\WMI:BatteryStaticData` fails with `Generic failure`, while `Battery Device IOCTL` (`SetupAPI` + `DeviceIoControl`) returns all static and live battery metrics (`DesignedCapacity`, `FullChargedCapacity`, `Capacity`, `Voltage`, signed `Rate`, `PowerState`) in `0.076 ms` avg without administrator rights, and `GetSystemPowerStatus` returns OS percentage and AC/runtime status in `0.009 ms` avg.
- **Decision**: Use `GetSystemPowerStatus` + `Battery Device IOCTL` as the primary 1-second reader (`wmi_age_ms = 0` per sample), keep `root\WMI` (`BatteryStatus`, `BatteryFullChargedCapacity`) as an optional fallback/cross-check, and import `powercfg /batteryreport /xml` once at session start.
- **Reversibility**: Easy (all readers sit behind the `BatteryReader` interface in `app/battery/`).

## DEC-004: Windows Startup Method (`HKCU\...\Run` Proposed)
- **Date**: 2026-12-04
- **Context**: Phase 0 probing confirmed that all required live and static battery interfaces work without administrator rights (`IsUserAnAdmin() == False`).
- **Decision**: Propose the standard non-elevated `HKEY_CURRENT_USER\Software\Microsoft\Windows\CurrentVersion\Run` method (section 8.1 item 2) rather than an elevated Task Scheduler task, pending owner confirmation at the Phase 0 gate.
- **Reversibility**: Easy (startup implementation is isolated in `app/services/`).

## DEC-005: Flag Any Percentage Decrease While Actively Charging as an Anomaly
- **Date**: 2026-12-05
- **Context**: Owner requested that any percentage decrease while the laptop is in the charging state (`charging=True`) must be flagged as an anomaly, even for a 1 percentage point drop (`delta_pct == -1`). Previously, `>= 2` pt drops while charging triggered an anomaly, whereas `-1` pt drops while charging were classified as `normal_decrease`.
- **Decision**: Keep the strict `>= 2` percentage point anomaly rule across all power states, and additionally classify any `-1` percentage point drop when `reading.charging is True` as an `abnormal_decrease` event with `classification="decrease_while_charging"` in `battery_anomalies` (and `anomaly_reason="decrease_while_charging"` in `context_json`/`detail_json`).
- **Reversibility**: Easy (isolated to `BatteryEventDetector.process` in `app/anomaly_detection/detector.py`).

## DEC-006: Flag Any Percentage Increase > 1% (>= 2 pts) as an Anomaly
- **Date**: 2026-12-05
- **Context**: Owner requested that an increase of more than 1 percentage point (`delta_pct >= 2`) must also be treated as an anomaly (for example `90 -> 94` or sudden multi-point jumps during charging).
- **Decision**: Classify `delta_pct == 1` as normal `EventType.INCREASE`, and `delta_pct >= 2` as `EventType.ABNORMAL_INCREASE` with a corresponding `BatteryAnomaly` record (`classification="abnormal_increase"`, `drop_points=-delta_pct`), surfaced across charts, Event History, Anomaly Explanations, Excel exports, and desktop notifications.
- **Reversibility**: Easy (isolated to `BatteryEventDetector.process` and downstream `ABNORMAL_INCREASE` handlers).
