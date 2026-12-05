# BatteryWatch

Windows 10 desktop battery behaviour monitor built for investigating percentage jumps (for example `100 -> 99 -> 98 -> 91 -> 90 -> 94 -> 93`) on a Dell XPS 15 7590.

## Features

- **Real Windows telemetry (1-second monotonic polling)**:
  - `GetSystemPowerStatus` (`ctypes` / `kernel32`): OS-reported integer `%`, AC status, charging flag, Windows estimated remaining runtime.
  - Battery Device IOCTL (`SetupAPI` + `DeviceIoControl`): live remaining capacity (`mWh`), full-charge capacity (`mWh`), design capacity (`mWh`), voltage (`mV`), signed charge/discharge rate (`mW`).
  - WMI `root\WMI` (`BatteryStatus`, `BatteryFullChargedCapacity`) fallback.
  - Session-start one-off `powercfg /batteryreport /xml` import for recent daily full-charge capacity history.
- **Strict, unsuppressed anomaly detection**:
  - Any drop of `>= 2` percentage points, any increase of `>= 2` percentage points (`> 1%`), or **any** percentage decrease (even `1` point) while actively charging is recorded as an anomaly with full context (`elapsed_s`, `after_gap`, charging/AC state, capacity values, and neutral `capacity_evidence` label) and explained by ID in the **Anomaly Explanations** tab.
  - Unchanged samples are still recorded every second; missing values are stored as `NULL` and displayed as `"Not available"`.
- **SQLite WAL storage with integrity recovery**:
  - Dedicated single-writer thread, schema migrations, `PRAGMA integrity_check` on startup, timestamped corruption quarantine and automatic backup restore, crash-gap detection, and scheduled/manual backups.
- **Live PySide6 + PyQtGraph dashboard & system tray**:
  - Dark and light themes, live timeline with change/anomaly markers and charging/discharging bands, 5 analysis charts, searchable/filterable/sortable Event History, tray notifications (saved to DB before notifying), single-instance enforcement, and automatic Windows startup (`HKCU\...\Run`).
- **Excel & CSV exports**:
  - 6-sheet OpenPyXL workbook (automatic write-only mode and continuation sheets for large telemetry, native Excel charts, frozen headers, filters, conditional formatting) and UTF-8 multi-table CSV bundle.

---

## Coverage & Hardware Limits

- **Windows Sign-In Scope**: BatteryWatch monitors **only while you are signed in to Windows**. Time spent shut down, asleep, hibernated, or at the sign-in screen before login is not covered; those intervals are recorded as explicit rows in `monitoring_gaps` and are never filled with synthetic readings.
- **Windows 10 Fast Startup**: A standard Windows 10 shutdown with Fast Startup enabled triggers a kernel hibernate transition. BatteryWatch handles `WM_QUERYENDSESSION`/`WM_ENDSESSION` to flush samples and close the session cleanly as `shutdown`, and records the offline gap at next sign-in.
- **Hardware-Specific Caveats (Dell XPS 15 7590)**: See [docs/METRICS.md](docs/METRICS.md) and [docs/HARDWARE_PROBE_REPORT.md](docs/HARDWARE_PROBE_REPORT.md). On this laptop, `CycleCount` is reported as `0` by Dell/LGC firmware, `ManufactureDate` and `Temperature` are unavailable, `current_ma_derived` is calculated from `rate_mw / voltage_mv`, and `est_runtime_sec` is a Windows estimate (`NULL` when on AC).

---

## Setup & Development Run

1. **Create and activate a virtual environment** (Python 3.10+ / verified on Python 3.15.2):
   ```powershell
   python -m venv .venv
   .\.venv\Scripts\Activate.ps1
   ```
2. **Install dependencies**:
   ```powershell
   pip install -r requirements.txt
   ```
3. **Database initialization**:
   The SQLite database is created and migrated automatically on first launch:
   - Development mode: `data\batterywatch.db` (backups in `data\backups\`, logs in `logs\`, exports in `exports\`).
   - Packaged EXE mode: `%LOCALAPPDATA%\BatteryWatch\batterywatch.db` (backups in `%LOCALAPPDATA%\BatteryWatch\backups\`, logs in `%LOCALAPPDATA%\BatteryWatch\logs\`, exports in `%LOCALAPPDATA%\BatteryWatch\exports\`).
4. **Run the application**:
   ```powershell
   .\.venv\Scripts\python.exe -m app.main
   ```
   Optional flags:
   - `--minimized`: start hidden in the system tray with monitoring already running
   - `--autostart`: autostart launch mode (hidden in tray, exits silently if already running)
   - `--data-dir <path>`: override the runtime data/logs/exports folder
   - `--install-startup` / `--remove-startup`: manage Windows sign-in registration from CLI

---

## Running Tests

```powershell
.\.venv\Scripts\python.exe -m pytest -v
```
Tests use temporary directories, temporary SQLite databases, `FakeBatteryReader`, and isolated `HKCU\Software\BatteryWatchTest_*` registry keys — they never touch the real database or real Windows `Run` key.

---

## Building the Standalone Executable

Build a windowed `--onedir` bundle (no console window) with PyInstaller:
```powershell
powershell -ExecutionPolicy Bypass -File scripts/build_exe.ps1
```
Output executable: `dist\BatteryWatch\BatteryWatch.exe`.

---

## Windows Startup Configuration

- **Method**: Standard non-elevated `HKEY_CURRENT_USER\Software\Microsoft\Windows\CurrentVersion\Run` value `BatteryWatch` (no administrator rights or UAC prompt required, verified in Phase 0).
- **Default Behaviour**: Enabled on first run. At Windows sign-in, BatteryWatch starts minimized to the system tray (`--minimized --autostart`) and begins 1-second monitoring immediately.
- **Disabling / Removing**:
  - Uncheck **Start with Windows** in the dashboard toolbar or the system tray menu, **or**
  - Disable `BatteryWatch` in Task Manager's **Startup** tab (BatteryWatch detects `StartupApproved` and respects it without re-enabling), **or**
  - Run `dist\BatteryWatch\BatteryWatch.exe --remove-startup` (or `.\.venv\Scripts\python.exe scripts/remove_startup.py`).

---

## Troubleshooting

- **Tray notifications not appearing**: Check Windows 10 **Focus Assist** and **Notifications & actions** settings. Even if Windows suppresses a toast, the anomaly is always saved to SQLite first, logged in `logs\batterywatch.log`, and highlighted in red in the dashboard.
- **Early sign-in read failures**: WMI/ACPI drivers can take a few seconds right after Windows logon. BatteryWatch retries early reads with exponential backoff and logs them without recording false battery events.
- **Database integrity error**: BatteryWatch never deletes a corrupt database. It moves the corrupt file aside as `batterywatch.corrupt_<timestamp>.db`, restores the newest valid backup from `backups\`, and notifies you in the dashboard.
- **Re-running the hardware probe**:
  ```powershell
  .\.venv\Scripts\python.exe scripts/probe_battery.py
  ```
