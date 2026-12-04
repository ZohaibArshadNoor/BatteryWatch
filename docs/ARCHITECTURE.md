# BatteryWatch Architecture, Module Plan, Testing Strategy, and Windows 10 Assessment

## 1. System Architecture

BatteryWatch is structured as a layered desktop application where telemetry acquisition, anomaly detection, persistence, analytics, exports, and desktop UI are strictly decoupled.

```
+-----------------------------------------------------------------------+
|                           PySide6 Desktop UI                          |
|  MainWindow | Live Chart (PyQtGraph) | Event History | Summary Cards  |
+---------------------------+-----------------------+-------------------+
                            |                       |
               Read-only SQLite              Qt Signals / State
                            |                       |
+---------------------------v-----------+   +-------v-------------------+
|         Analytics & Exports           |   |    Services & Notify      |
|  analytics/ | exports/ (XLSX, CSV)    |   |  Tray | Startup | Toast   |
+---------------------------------------+   +-------+-------------------+
                            ^                       ^
                            |                       |
+---------------------------+-----------------------+-------------------+
|                       Monitoring Engine (Worker Thread)               |
|  1s Monotonic Scheduler -> BatteryReader -> Pure AnomalyDetector      |
|  Power Broadcast / Gap Detector -> Immediate Events + Buffered Samples|
+---------------------------+-----------------------+-------------------+
                            |
                            v (single-writer queue)
+-----------------------------------------------------------------------+
|                    SQLite Writer Thread & Storage                     |
|  WAL Mode | Integrity Check | Migrations | Automated Backups          |
+-----------------------------------------------------------------------+
```

### Core Architectural Principles
1. **Hardware Abstraction (`app/battery/`)**: All Windows-specific calls sit behind an abstract `BatteryReader` interface returning a normalized `BatteryReading` dataclass. Production uses `WindowsBatteryReader` (`GetSystemPowerStatus` + `Battery Device IOCTL` + optional WMI `root\WMI` cross-check + `powercfg` session-start import). Tests use `FakeBatteryReader`.
2. **Pure Event & Anomaly Engine (`app/anomaly_detection/`)**: Zero dependencies on Qt, SQLite, or Windows APIs. Takes an ordered stream of `BatteryReading` objects + gap metadata and outputs deterministic events and anomalies.
3. **Single-Writer SQLite Persistence (`app/database/`)**: One dedicated writer thread owns all SQLite writes using WAL mode. Events, anomalies, and gaps commit immediately; raw 1-second samples flush at least every 5 seconds or immediately alongside any event. UI and export threads open separate read-only connections.
4. **Honest Telemetry Classification**: Every field is explicitly tracked as `reported`, `derived`, `estimated`, or `unavailable` (`NULL` in SQLite, `"Not available"` in UI, empty or `"Not available"` in exports).
5. **Non-Blocking Resilience**: Collection, database writes, and exports never run on the GUI thread. Read errors, database hiccups, or notification failures are logged and buffered without dropping monitoring continuity.

---

## 2. Module Plan & Responsibilities

| Phase | Package / Module | Responsibility | Key Interfaces / Dependencies |
| --- | --- | --- | --- |
| 1 | `app/core/` | Shared dataclasses (`BatteryReading`, `BatteryEvent`, `BatteryAnomaly`, `MonitoringGap`), enums (`EventType`, `MetricKind`, `GapCause`, `CapacityEvidence`), constants | Pure stdlib |
| 1 | `app/config/` | Runtime paths (`%LOCALAPPDATA%\BatteryWatch\` in packaged mode vs `data/` in dev mode), thresholds, polling config | Pure stdlib |
| 1 | `app/battery/` | `BatteryReader` ABC, `WindowsBatteryReader` (`GetSystemPowerStatus` + IOCTL primary + WMI `root\WMI` fallback), `PowerCfgImporter`, `FakeBatteryReader` | `ctypes`, `subprocess`, `xml.etree` |
| 1 | `app/monitoring/` | 1-second monotonic polling loop, startup retry with backoff, gap detection (> 3s monotonic/wall check), Win32 `WM_POWERBROADCAST` suspend/resume listener | `app/battery/`, `app/core/` |
| 2 | `app/database/` | Schema v1 migrations, `PRAGMA integrity_check` + corruption quarantine/restore, single-writer thread with bounded retry buffer, read-only connection helper, startup/scheduled/manual backups | `sqlite3`, `app/core/`, `app/config/` |
| 3 | `app/anomaly_detection/` | Pure strict detector (`drop >= 2%` -> anomaly in any state), normal decrease (`1%`), increase, charging/AC changes, capacity heuristics (`>2%` FCC, `>3%` rem/FCC), neutral `capacity_evidence` label | `app/core/` |
| 3 | `app/analytics/` | Charging/discharging session builder, summary metrics (duration, rates, totals), safe NULL propagation | `app/core/`, `app/database/` |
| 4 | `app/utils/` (logging) | Rotating file logger, `application_logs` DB sink, global `sys.excepthook` & thread exception hook | `logging`, `app/database/` |
| 5 | `app/charts/` | PyQtGraph live percentage plot (change markers, anomaly highlights, charging/discharging shaded bands, downsampling for display) + 4 secondary analysis charts | `PySide6`, `pyqtgraph` |
| 5 | `app/ui/` | `MainWindow`, status cards, summary cards, searchable/filterable/sortable Event History table, Settings dialog, dark/light themes | `PySide6`, `app/charts/`, `app/analytics/` |
| 6 | `app/notifications/` | `QSystemTrayIcon` anomaly alerts (saved to DB first, attempt/result logged) | `PySide6`, `app/core/` |
| 6 | `app/services/` | System tray controller, single-instance lock (`QLocalServer`/named mutex), Windows startup registration (`HKCU\...\Run` + `StartupApproved` check + self-repair), `WM_QUERYENDSESSION`/`WM_ENDSESSION` clean shutdown handler | `PySide6`, `winreg`, `ctypes` |
| 7 | `app/exports/` | Worker-thread OpenPyXL 6-sheet workbook (write-only mode for large Raw Telemetry, native charts, conditional formatting) and UTF-8 multi-file CSV exporter | `openpyxl`, `pandas`, `csv`, `app/database/` |
| 8 | `scripts/`, `README.md`, `docs/` | PyInstaller `--onedir --windowed` build script, startup removal script, full user/troubleshooting docs | `PyInstaller` |

---

## 3. Testing Strategy

All automated tests run via `pytest` (with `pytest-qt` for UI/tray tests) against temporary directories, temporary SQLite files, and test registry subkeys (`HKEY_CURRENT_USER\Software\BatteryWatchTest\...`) — **never** touching the live user database or real Windows `Run` key.

### Test Layers
1. **Unit Tests (Pure Logic & Fake Reader)**
   - **Anomaly Detector**: Full section 12 percentage sequences (`100->99`, `99->98`, `98->97`, `97->95`, `95->90`, `90->91`, `91->95`, `95->95`), consecutive unsuppressed anomalies, anomalies while charging or on AC-not-charging, `after_gap` tagging, capacity heuristics (`>2%` FCC, `>3%` remaining/FCC), `capacity_evidence` labels (`capacity_moved_with_percent`, `capacity_did_not_move`, `capacity_unavailable`), NULL propagation when capacity/voltage/rate inputs are missing.
   - **Analytics**: Session stitching, discharge rate (% / hr), summary cards returning `None` ("Not available") when data is absent.
2. **Integration Tests (Database, Monitor Loop, Notifications, Startup, Exports)**
   - **Database**: Migration application, WAL mode, unique event constraints (no duplicates), crash recovery (`crash_detected` closing previous open session + recording gap), `PRAGMA integrity_check` failure -> timestamped quarantine + restore from latest backup, bounded memory buffer recovery when DB is temporarily locked/unavailable.
   - **Monitor Loop**: `FakeBatteryReader` feeding missing/NULL fields, simulated API failures, early startup read failures retried with backoff without emitting false events, sleep/resume events and gap recording (> 3s).
   - **Services & Notifications**: Notification failure caught/logged without blocking DB save; single-instance rejection; startup key creation, path self-repair, removal, and respecting `StartupApproved` owner-disabled state (isolated test registry key); `WM_ENDSESSION` flush and `shutdown` session closure; `--minimized --autostart` launch behaviour.
   - **Exports**: Excel 6-sheet output, formatting/filters/frozen panes, large-row write-only mode (> 100k rows tested cleanly), empty range handling, CSV UTF-8 + ISO offset + empty NULL fields.
3. **Hardware Smoke Verification (Manual / Non-CI)**
   - Live check against real Dell XPS 15 7590 telemetry (`scripts/probe_battery.py` and packaged executable tray/autostart verification across real Windows sign-out/sign-in).

---

## 4. Windows 10 Compatibility Assessment

- **Target OS**: Windows 10 (verified on `10.0.19045`, 22H2). No Windows 11 APIs (such as Win11-only taskbar/mica/power APIs) are used anywhere in the plan.
- **Win32 & Kernel APIs**:
  - `GetSystemPowerStatus` (`kernel32.dll`): Stable since Windows XP; verified working in `0.009 ms`.
  - `SetupAPI` + `DeviceIoControl` (`IOCTL_BATTERY_QUERY_TAG`, `IOCTL_BATTERY_QUERY_INFORMATION`, `IOCTL_BATTERY_QUERY_STATUS`): Standard Windows battery class driver IOCTLs; verified working without admin rights in `0.076 ms`.
  - `WM_POWERBROADCAST` (`PBT_APMSUSPEND`, `PBT_APMRESUMEAUTOMATIC`, `PBT_APMRESUMESUSPEND`) & `WM_QUERYENDSESSION` / `WM_ENDSESSION`: Standard Win32 window messages supported in Qt's `QAbstractNativeEventFilter` on Windows 10. Note Windows 10 Fast Startup turns normal shutdown into a kernel hibernation transition; both `shutdown` end-reason and resume/gap detection handle this cleanly.
- **Notifications**: `QSystemTrayIcon.showMessage()` uses the native Windows 10 Action Center toast balloon mechanism with no external COM/WinRT toast dependencies required (consistent with section 8 baseline).
- **Startup Registration**: `HKCU\Software\Microsoft\Windows\CurrentVersion\Run` + `HKCU\Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run` are standard Windows 10 registry paths. Probe confirmed **no admin privileges are needed**, avoiding Task Scheduler UAC prompts.
- **Python 3.15.2 Packaging Check**: `pip install --dry-run` confirmed binary wheels exist for `PySide6-6.12.1`, `pyqtgraph-0.14.0`, `pandas-3.1.2`, `openpyxl-3.1.5`, `pywin32-312`, `WMI-1.5.1`, `pytest-9.2.0`, `pytest-qt-4.5.0`, and `pyinstaller-6.22.3`. PySide6 6.12 uses Qt 6, which fully supports Windows 10 1809+ (target machine is 19045 / 22H2).

---

## 5. Commit Plan

Each phase ends with passing tests, updated `PROJECT_PROGRESS.md` and docs, and dedicated commits:

1. **Phase 0**: `chore: initial project structure and gitignore` -> `phase 0: add hardware probe report, architecture, and planning docs`
2. **Phase 1**: `feat(battery): Windows battery monitoring engine`
3. **Phase 2**: `feat(database): SQLite database implementation`
4. **Phase 3**:
   - `feat(detection): battery event detection`
   - `feat(detection): anomaly detection engine`
5. **Phase 4**: `feat(logging): application logging`
6. **Phase 5**:
   - `feat(ui): live dashboard`
   - `feat(charts): chart implementation`
7. **Phase 6**:
   - `feat(notifications): Windows notifications`
   - `feat(services): system tray integration and Windows startup`
8. **Phase 7**:
   - `feat(exports): Excel export`
   - `feat(exports): CSV export`
9. **Phase 8**:
   - `test: automated testing`
   - `build: final application packaging and documentation`
