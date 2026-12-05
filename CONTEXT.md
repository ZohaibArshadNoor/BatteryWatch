# BatteryWatch Project Context

## 1. Purpose & Problem Statement
BatteryWatch is a Windows 10 desktop telemetry monitor built to investigate sudden battery percentage jumps (e.g., `100 -> 99 -> 98 -> 91 -> 90 -> 94 -> 93`) on a **Dell XPS 15 7590** (`Windows-10-10.0.19045-SP0`). Its goal is to record raw, timestamped evidence without assuming a root cause, allowing comparison between Windows' displayed integer percentage and raw hardware-reported capacity/voltage/rate values.

## 2. Stack & Environment
- **Target OS**: Windows 10 (`10.0.19045`, no Windows 11-only APIs)
- **Python**: `3.15.2` (64-bit) in `.venv`
- **Core Packages** (`requirements.txt`): `PySide6_Essentials==6.12.1`, `pyqtgraph==0.14.0`, `pandas==3.1.2`, `openpyxl==3.1.5`, `pywin32==312`, `WMI==1.5.1`, `pytest==9.2.0`, `pytest-qt==4.5.0`, `pyinstaller==6.22.3`
- **Build Artifact**: PyInstaller `--onedir --windowed` bundle at `dist\BatteryWatch\BatteryWatch.exe` (via `scripts\build_exe.ps1`)

## 3. Hardware Probe Reality (Dell XPS 15 7590)
Verified by `scripts\probe_battery.py` (see `docs\HARDWARE_PROBE_REPORT.md` and `docs\METRICS.md`):
- **No administrator privileges required** for live or static battery telemetry.
- **Primary 1-second sources**:
  - `GetSystemPowerStatus` (`ctypes` / `kernel32`): OS integer `percent`, `ac_online`, `charging`, Windows estimated runtime (`< 0.05 ms`).
  - Battery Device IOCTL (`SetupAPI` + `DeviceIoControl`): live `remaining_mwh`, `full_charge_mwh`, `design_mwh` (`91200 mWh`), `voltage_mv`, signed `rate_mw`, and power state flags (`< 0.1 ms` warm).
- **Fallbacks & Session-Start Import**:
  - `root\WMI` (`BatteryStatus`, `BatteryFullChargedCapacity`) works without admin as fallback; `root\WMI:BatteryStaticData` fails with `Generic failure` on this machine (worked around by IOCTL).
  - `powercfg /batteryreport /xml` runs once in a background thread at session start for daily historical full-charge capacity.
- **Unavailable / Firmware-Limited Fields**:
  - `CycleCount` consistently reports `0` from firmware; `ManufactureDate` and `Temperature` are not exposed (`NULL`); `current_ma_derived` is calculated only when both `rate_mw` and `voltage_mv > 0` are present; Windows runtime estimates are `NULL` when on AC.

## 4. Architecture & Codebase Map
- `app\core\` (`enums.py`, `models.py`): Shared dataclasses (`BatteryReading`, `BatteryEvent`, `BatteryAnomaly`, `MonitoringGap`, `PowerCfgReport`) and classification enums (`MetricKind`, `EventType`, `GapCause`, `SessionEndReason`, `CapacityEvidence`).
- `app\config\settings.py`: `AppConfig` path resolution (`%LOCALAPPDATA%\BatteryWatch\` when packaged vs `data\` in development mode) and thresholds.
- `app\battery\`: `BatteryReader` ABC (`interface.py`), `WindowsBatteryReader` (`windows_reader.py`), `PowerCfgImporter` (`powercfg_importer.py`), and test-only `FakeBatteryReader` (`fake_reader.py`).
- `app\monitoring\`: 1-second monotonic scheduler, startup retry with exponential backoff, >3s gap detection (`monitor.py`), and Win32 `WM_POWERBROADCAST` / `WM_ENDSESSION` message classifier (`power_events.py`).
- `app\database\`: Schema migrations (`migrations.py`), WAL connection & `PRAGMA integrity_check` + quarantine/backup recovery (`connection.py`), dedicated single-writer thread (`writer.py`), and read-only query repository (`queries.py`).
- `app\anomaly_detection\`: Pure-logic `BatteryEventDetector` (`detector.py`), `PowerSessionTracker` (`session_tracker.py`), and `explain_anomaly` (`explanation.py`). Zero GUI, SQLite, or Windows dependencies.
- `app\analytics\summary.py`: `compute_dashboard_summary` and `compute_battery_health_pct` with strict `None` propagation.
- `app\charts\widgets.py`: PyQtGraph `LiveBatteryChart` (with display-only `downsample_xy` and charging/discharging bands) and 5-panel `AnalysisChartsWidget`.
- `app\ui\`: `MainWindow` (`main_window.py`), `EventHistoryWidget` (`event_history.py`), `AnomalyExplanationsWidget` (`anomaly_explanations.py`), `ExportDialog` (`export_dialog.py`), `status_panel.py`, `summary_cards.py`, and dark/light `themes.py`.
- `app\notifications\notifier.py`: `AnomalyNotifier` formatting and logging tray notifications (always called after DB persistence).
- `app\services\`: `TrayController` + `WindowsNativeEventFilter` (`tray.py`), Win32 mutex + local socket `SingleInstanceGuard` (`single_instance.py`), and non-elevated `HKCU\...\Run` + `StartupApproved` `WindowsStartupManager` (`startup.py`).
- `app\exports\`: OpenPyXL 6-sheet workbook with write-only large-data and continuation-sheet support (`excel_export.py`), UTF-8 CSV bundle (`csv_export.py`), and background export `QThread` (`worker.py`).
- `app\utils\logging_setup.py`: Rotating file logger (`logs\batterywatch.log`), SQLite `application_logs` sink, and `sys.excepthook` / `threading.excepthook`.
- `app\main.py`: `BatteryWatchController` (seeds detector from last valid sample on restart, queries full persisted history for Event History / Anomaly Explanations / Gaps tabs while keeping live charts range-scoped) and CLI (`--minimized`, `--autostart`, `--install-startup`, `--remove-startup`, `--data-dir`).

## 5. Key Rules & Invariants
1. **Strict Anomaly Rule**: Any drop of `>= 2` percentage points or any increase of `>= 2` percentage points (`> 1%`, `abnormal_increase`) between consecutive valid readings is flagged as an anomaly regardless of elapsed time, power state, or gaps (tagged `after_gap=True` when crossing a gap). Additionally, any percentage decrease (even `1` point, classified as `decrease_while_charging`) while `charging=True` is flagged as an anomaly. Never suppress or merge repeated anomalies.
2. **Data Honesty**: Missing values stay `NULL` in SQLite, display as `"Not available"` in UI, and export as empty/`"Not available"`. Never interpolate or fabricate readings for sleep/offline gaps.
3. **Save-First Ordering**: Events and anomalies commit synchronously to SQLite before desktop notifications are dispatched.
4. **Key Reference Docs**: `BatteryWatch_SPEC.md`, `PROJECT_PROGRESS.md`, `README.md`, `docs\ARCHITECTURE.md`, `docs\DECISIONS.md`, `docs\HARDWARE_PROBE_REPORT.md`, `docs\METRICS.md`.
