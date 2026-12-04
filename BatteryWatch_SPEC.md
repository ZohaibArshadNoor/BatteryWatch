# BatteryWatch: Windows Battery Behaviour Monitor

Implementation specification for Antigravity IDE

Read this whole file before doing anything. Then follow section 2 (the working rules) and start with Phase 0 in section 14. Do not start writing application code until Phase 0 is finished and committed.


## 1. Purpose

The owner's laptop reports battery percentages that jump. Typical example: 100, 99, 98, 91, 90, 94, 93. The goal of this application is to collect real evidence about when and how these jumps happen, so the owner can work out whether the cause is Windows reporting, calibration, battery wear, firmware or drivers, power management, or something else.

Do not assume the cause. Record what Windows and the hardware report, label every value honestly, and never claim the physical battery lost a given amount of energy just because the displayed percentage dropped.

Target machine:

- Dell XPS 15 7590
- Windows 10 (must not depend on Windows 11 features)
- Python, PySide6, SQLite, Pandas, OpenPyXL, PyQtGraph
- Windows integration through the Win32 API, WMI, PowerShell and other suitable interfaces

The stack above is already decided. If you find a strong technical reason to change any part of it, explain the reason and wait for approval before changing it.

Priorities, in order: accuracy, data integrity, traceability, real hardware readings, then appearance.


## 2. Working rules for the agent

Git is mandatory from the start.

1. Before writing any code: inspect the project directory, confirm Python and Git are installed and report their versions, create the folder structure, run `git init` if there is no repository, add a proper `.gitignore`, write the first architecture document, and commit.
2. Build one module at a time. Before each module, state what it does, which files it creates, which existing files it changes, how it connects to other modules, and how it will be tested.
3. After each module: run its tests, check for errors, review the code, update the docs, stage only the relevant files, and commit with a clear message.
4. After each module, report: files created or changed, what now works, tests run and their results, the commit hash, and remaining issues.
5. Keep `PROJECT_PROGRESS.md` in the repository root up to date after every module.
6. Never make a fake commit. Never mark a module complete unless it is implemented and its tests pass. If tests fail, fix them before moving on.
7. Never use destructive Git commands (no `reset --hard`, no force push, no deleting history) and never overwrite or delete files you did not create.
8. Do not build the whole application in one step. Do not stop at a prototype or a dashboard with dummy values. The finished application must read real Windows battery data.
9. Simulated data is allowed in tests only. It must never appear in the real application database or be presented as a real measurement.
10. If a decision is important and cannot be undone easily, ask the owner first. Otherwise use sensible defaults, write the decision into `docs/DECISIONS.md`, and continue.


## 3. Data honesty rules

These apply to every module.

- A value that cannot be read is stored as NULL. Never fill in, interpolate or invent values.
- Every stored metric belongs to one of four kinds, and the code and docs must make the kind clear: reported (returned directly by Windows or the hardware), derived (calculated by this application from reported values), estimated (an estimate produced by Windows, such as remaining runtime), or unavailable.
- The UI and exports must show NULL as "Not available", never as 0.
- Percentages from Windows are whole numbers. Treat them as a coarse, possibly delayed display value and not as a precise measurement of stored energy.
- Do not invent readings for periods when the application was not running or the computer was asleep. Record the gap instead.


## 4. Battery data collection

### 4.1 Interfaces to use

Probe all of these in Phase 0 and use whichever the machine actually exposes.

1. `GetSystemPowerStatus` (through `ctypes`/`pywin32`). Gives integer percentage, AC line status, charging flag, and Windows' estimated remaining time. Cheap enough to call every second.
2. WMI `root\WMI` classes, which usually carry the detailed values:
   - `BatteryStatus`: RemainingCapacity (mWh), Voltage (mV), ChargeRate and DischargeRate (mW), PowerOnline, Charging, Discharging, Critical.
   - `BatteryFullChargedCapacity`: FullChargedCapacity (mWh).
   - `BatteryStaticData`: DesignedCapacity, manufacturer, chemistry and similar static fields.
   - `BatteryCycleCount`: CycleCount, if the hardware reports it.
3. WMI `root\cimv2` `Win32_Battery`: EstimatedChargeRemaining, BatteryStatus, EstimatedRunTime, DesignVoltage. Coarser, used as a cross-check.
4. Optional, only if the above are missing or inconsistent: the battery device IOCTL interface (`IOCTL_BATTERY_QUERY_STATUS`, `IOCTL_BATTERY_QUERY_INFORMATION` through SetupAPI and `DeviceIoControl`).
5. `powercfg /batteryreport` as a one-off import at the start of a monitoring session, to capture design capacity, full charge capacity and cycle count history. It is not used for live polling. Some `powercfg` options need administrator rights; handle that gracefully.

Do not assume every metric exists on this laptop. WMI battery classes sometimes need administrator rights or return nothing.

### 4.2 Fields to capture per sample

- UTC timestamp and local UTC offset
- Monotonic clock value (milliseconds), for measuring real elapsed time even if the system clock changes
- Percentage from `GetSystemPowerStatus`, and a field naming which source it came from
- AC online, charging, discharging
- Remaining capacity (mWh), full-charge capacity (mWh), design capacity (mWh), when available
- Derived percentage = remaining capacity / full-charge capacity, stored separately and clearly labelled derived. This is important for the investigation: it lets the owner compare the displayed percentage with the raw capacity values. If the displayed percentage drops by 7 points and the capacity-based figure does not move, that points to reporting. If both drop, that points elsewhere.
- Voltage (mV)
- Charge or discharge rate (mW). Current in mA is only stored if the hardware reports it. If it is calculated from rate and voltage, store it in a separate column named as derived.
- Windows estimated remaining runtime (seconds)
- How long the reading took (milliseconds), and the raw reading as JSON for later diagnosis

### 4.3 Polling

- Sample every 1 second. Schedule against the monotonic clock so the interval does not drift.
- The raw sample table keeps every sample, including unchanged ones. Nothing is discarded.
- In Phase 0, measure how long each interface takes. If the WMI `root\WMI` queries are too slow to run every second without load, poll them at a slower interval (for example every 2 to 5 seconds). In that case, carry the last WMI values forward into the one-second samples only if each sample records the age of those values, and document it. Never present a carried-forward value as freshly read.
- A failed or slow read must never crash the monitor. Log it, store the sample with NULLs and an error note, and continue.
- Run collection on a worker thread, not the GUI thread.

### 4.4 Sleep, resume and gaps

- Listen for Windows power broadcast messages (suspend, resume) and also detect gaps by comparing elapsed monotonic and wall-clock time between samples (default: a gap is more than 3 seconds between expected samples).
- Record every gap in a `monitoring_gaps` table with start, end, duration and the best-known cause: sleep, hibernate, shutdown, crash, read failure or unknown.
- On startup, check whether the previous monitoring session ended cleanly. If not, close it with an end reason of `crash_detected` or `unknown` and record the gap.
- Log a resume event explicitly. Large drops right after resume are an important pattern for this investigation, so they must be easy to find.


## 5. Event and anomaly detection

### 5.1 Strict anomaly rule

Compare each new reading with the previous observed reading.

- A decrease of 2 or more percentage points is an ANOMALY.
- A decrease of exactly 1 point is a normal decrease.
- 100 to 99, 99 to 98, 98 to 97: normal. 97 to 95: anomaly. 95 to 90: anomaly. 90 to 89: normal.
- No time-based threshold. The rule applies whether the drop took one second or many.
- Every genuine anomaly is recorded. Never suppress or merge repeated anomalies.
- The rule applies in every power state (discharging, charging, on AC and not charging).

### 5.2 Context the rule must not hide

The rule stays strict, but each anomaly also stores context so the owner can filter later without changing the rule:

- elapsed seconds between the previous and current reading (store this on every event, not only anomalies)
- whether the previous reading came from before a gap or restart (`after_gap` flag and gap length)
- charging state and AC state at both readings
- previous and current remaining capacity and full-charge capacity, voltage, and rate, where available
- a neutral capacity evidence label: `capacity_moved_with_percent`, `capacity_did_not_move`, or `capacity_unavailable`. It is based on comparing the change in derived percentage with the change in displayed percentage. It is descriptive only and must never be worded as a diagnosis.

A drop across a gap or restart is still classified as an anomaly under the strict rule, but it is tagged so it can be filtered.

### 5.3 Other events to detect and store separately

1. Percentage increase. Recorded as an event, not automatically an anomaly.
2. Percentage decrease of exactly 1 point (normal decrease).
3. Charging state change (charging to discharging and back).
4. AC connection change (connected, disconnected).
5. Monitoring interruption or unexpected shutdown (from the gap logic above).
6. Sudden change in reported capacity. Two checks, both with configurable thresholds and documented as heuristics separate from the strict rule: full-charge capacity changing by more than 2 percent of its previous value between readings, and remaining capacity changing by more than 3 percent of full-charge capacity in one sample interval.
7. System sleep and resume.

An unchanged percentage creates no percentage event, but the sample is still stored.

Events must be written immediately when detected, not held until the next batch.

### 5.4 Architecture of the detector

The detector must be pure logic with no dependency on the GUI, the database or Windows. It receives readings in order and returns events. This is what makes it testable with simulated sequences.


## 6. Database

SQLite, with schema versioning and migrations from the first version.

Requirements:

- Timestamps stored as UTC ISO 8601 text with millisecond precision, plus the local UTC offset in minutes for display.
- Unique primary keys, appropriate indexes, and transactions.
- Prevent duplicate event records with unique constraints.
- Never silently overwrite or delete history. No automatic retention or cleanup.
- WAL mode. Events and anomalies are committed immediately. Raw samples may be buffered and flushed at least every 5 seconds or immediately when an event occurs.
- Writes go through one dedicated writer thread. The UI reads through separate read-only connections.
- Automatic backup on startup and on a schedule, plus a manual backup option. Keep several recent backups.
- On startup, run `PRAGMA integrity_check`. If the database is corrupt, never delete it. Move it aside with a timestamped name, restore the latest good backup if one exists, tell the user clearly, and start a fresh database if necessary.
- Packaged mode stores data in `%LOCALAPPDATA%\BatteryWatch\`. Development mode may use the project `data/` folder. Make the location configurable.

Starting schema (adjust as needed, and record changes in the migration files):

```sql
CREATE TABLE schema_version (
    version INTEGER PRIMARY KEY,
    applied_utc TEXT NOT NULL,
    description TEXT
);

CREATE TABLE monitoring_sessions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    start_utc TEXT NOT NULL,
    end_utc TEXT,
    end_reason TEXT,            -- clean_exit, crash_detected, shutdown, unknown
    tz_offset_min INTEGER NOT NULL,
    app_version TEXT,
    notes TEXT
);

CREATE TABLE battery_samples (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id INTEGER NOT NULL REFERENCES monitoring_sessions(id),
    ts_utc TEXT NOT NULL,
    tz_offset_min INTEGER NOT NULL,
    mono_ms INTEGER NOT NULL,
    percent INTEGER,
    percent_source TEXT,
    ac_online INTEGER,
    charging INTEGER,
    discharging INTEGER,
    remaining_mwh INTEGER,
    full_charge_mwh INTEGER,
    design_mwh INTEGER,
    derived_percent REAL,       -- derived: remaining / full_charge
    voltage_mv INTEGER,
    rate_mw INTEGER,            -- signed or paired charge/discharge rate as reported
    current_ma_derived REAL,    -- derived only, NULL if not calculable
    est_runtime_sec INTEGER,    -- estimated by Windows
    wmi_age_ms INTEGER,         -- age of the detailed WMI values in this sample
    read_latency_ms INTEGER,
    read_error TEXT,
    raw_json TEXT
);
CREATE INDEX idx_samples_ts ON battery_samples(ts_utc);
CREATE INDEX idx_samples_session ON battery_samples(session_id, ts_utc);

CREATE TABLE battery_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id INTEGER NOT NULL REFERENCES monitoring_sessions(id),
    sample_id INTEGER REFERENCES battery_samples(id),
    ts_utc TEXT NOT NULL,
    tz_offset_min INTEGER NOT NULL,
    event_type TEXT NOT NULL,   -- normal_decrease, abnormal_decrease, increase, charging_change,
                                -- ac_change, capacity_change, interruption, sleep, resume
    prev_percent INTEGER,
    curr_percent INTEGER,
    change INTEGER,
    charging INTEGER,
    ac_online INTEGER,
    elapsed_s REAL,
    after_gap INTEGER NOT NULL DEFAULT 0,
    detail_json TEXT,
    UNIQUE (session_id, sample_id, event_type)
);
CREATE INDEX idx_events_ts ON battery_events(ts_utc);
CREATE INDEX idx_events_type ON battery_events(event_type);

CREATE TABLE battery_anomalies (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id INTEGER NOT NULL UNIQUE REFERENCES battery_events(id),
    session_id INTEGER NOT NULL REFERENCES monitoring_sessions(id),
    ts_utc TEXT NOT NULL,
    prev_ts_utc TEXT,
    prev_percent INTEGER NOT NULL,
    curr_percent INTEGER NOT NULL,
    drop_points INTEGER NOT NULL,
    classification TEXT NOT NULL,
    capacity_evidence TEXT,
    charging INTEGER,
    ac_online INTEGER,
    elapsed_s REAL,
    after_gap INTEGER NOT NULL DEFAULT 0,
    prev_remaining_mwh INTEGER,
    curr_remaining_mwh INTEGER,
    prev_full_charge_mwh INTEGER,
    curr_full_charge_mwh INTEGER,
    voltage_mv INTEGER,
    rate_mw INTEGER,
    context_json TEXT
);

CREATE TABLE charging_sessions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    monitoring_session_id INTEGER NOT NULL REFERENCES monitoring_sessions(id),
    start_utc TEXT NOT NULL,
    end_utc TEXT,
    start_percent INTEGER,
    end_percent INTEGER,
    duration_s REAL,
    ac_info TEXT,
    end_reason TEXT
);

CREATE TABLE discharging_sessions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    monitoring_session_id INTEGER NOT NULL REFERENCES monitoring_sessions(id),
    start_utc TEXT NOT NULL,
    end_utc TEXT,
    start_percent INTEGER,
    end_percent INTEGER,
    duration_s REAL,
    observed_rate_pct_per_hour REAL,
    end_reason TEXT
);

CREATE TABLE monitoring_gaps (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id INTEGER REFERENCES monitoring_sessions(id),
    gap_start_utc TEXT NOT NULL,
    gap_end_utc TEXT NOT NULL,
    duration_s REAL NOT NULL,
    cause TEXT                  -- sleep, hibernate, shutdown, crash, read_failure, unknown
);

CREATE TABLE application_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts_utc TEXT NOT NULL,
    level TEXT NOT NULL,
    module TEXT,
    message TEXT NOT NULL,
    exc_text TEXT
);

CREATE TABLE application_settings (
    key TEXT PRIMARY KEY,
    value TEXT,
    updated_utc TEXT NOT NULL
);
```


## 7. Dashboard

A clean desktop interface in PySide6 with dark and light themes. Prefer readability over decoration. Anomalies in red, normal changes in green or neutral, increases in a distinct third colour. The window must resize cleanly.

Main status area:

- current percentage
- charging or discharging indicator
- AC status
- battery health (full-charge capacity against design capacity), only if both are available
- voltage
- capacity (remaining and full-charge)
- estimated remaining time, labelled as a Windows estimate
- monitoring status (running, paused, error, last sample time)

Live chart (PyQtGraph):

- X-axis timestamp, Y-axis percentage
- visible markers for each percentage change, anomalies in red, normal decreases separate, increases distinct
- shaded bands for charging and discharging periods
- zoom and scroll, plus a selector for historical time ranges
- decimate or downsample for display when the range is large, but never alter stored data
- the chart updates without freezing the interface

Other charts:

1. Percentage over time
2. Discharge rate over time
3. Charging and discharging session comparison
4. Anomalies over time
5. Reported capacity over time (only when data exists; otherwise show a clear "not available on this device" message)

Summary cards: total monitoring duration, total decreases, total increases, number of anomalies, fastest observed decrease, average observed discharge rate, total charging sessions, total discharging sessions. Any card that cannot be computed shows "Not available".

Event history screen: a searchable, filterable, sortable table with columns Event ID, Date, Timestamp, Previous %, Current %, Change, Event type, Charging state, AC state, Anomaly status. Filters: all events, normal decreases, abnormal decreases, increases, charging events, discharging events, AC changes. Sorting by timestamp and by change. Also add filters for "after gap" and for the capacity evidence label, since those matter for this investigation.


## 8. Notifications, tray and startup

- On every anomaly, show a Windows desktop notification with the previous percentage, current percentage, the drop in points and the exact time. For example:

  BATTERY ANOMALY DETECTED
  Previous reading: 98%
  Current reading: 95%
  Drop: 3 percentage points
  Time: 10:05:04

- Save the anomaly to the database first, then notify. A notification failure must not prevent saving, and must be logged.
- Windows may throttle or suppress toasts (Focus Assist, notification limits). Log every notification attempt and its result, and keep the anomaly highlighted in the dashboard regardless.
- Use `QSystemTrayIcon` messages as the baseline. Add a toast library only if there is a clear benefit on Windows 10.
- System tray icon with a menu (open dashboard, pause or resume, export, exit). Closing the window hides it to the tray and monitoring continues. Only the explicit Exit option stops monitoring.
- Start with Windows is on by default and starts monitoring automatically at sign-in. The full requirements are in section 8.1.
- Allow only one running instance at a time.


### 8.1 Start with Windows

BatteryWatch must start by itself every time the owner signs in to Windows, begin monitoring straight away, and sit in the system tray without opening a window. This is on by default. The owner should never have to launch it by hand.

1. Registration. On first run the application registers itself for startup and shows one tray message saying that it will start with Windows and where to turn that off.

2. Default method. Add a value named `BatteryWatch` under `HKEY_CURRENT_USER\Software\Microsoft\Windows\CurrentVersion\Run`. The command is the full, quoted path to the packaged executable followed by `--minimized --autostart`. This needs no administrator rights. In development mode, point it at `pythonw.exe` and the project entry point so no console window appears, and label it clearly as a development registration.

3. Elevated method, only if needed. If Phase 0 shows that the detailed WMI battery values need administrator rights, a Run key cannot start the app elevated without a prompt at every sign-in. In that case use a Task Scheduler task that triggers at logon for the current user and runs with highest privileges, with the same arguments. Creating it needs one UAC approval at setup. Do not choose this method on your own: ask the owner first, and record the outcome in `docs/DECISIONS.md`.

4. What an autostart launch does. No main window is shown, only the tray icon. Monitoring starts immediately without waiting for a click. The single-instance check applies, so if the app is already running the new process exits quietly. Do not add an artificial delay, because that would lose readings. Windows may still start login items a few seconds after sign-in, and WMI may not be ready right then. If early reads fail, retry with backoff and log them. Failed reads are not anomalies and must not be recorded as battery events.

5. Turning it off and on. There is a Start with Windows toggle in the settings screen and in the tray menu. Turning it off removes the registration, and turning it on recreates it. Also provide a command line option and a script that remove the registration, and make sure any uninstall step does the same.

6. Self-repair and respecting the owner. At each launch, if the setting is on, check that the registered path matches the current executable and fix it if the executable has moved. If the owner has disabled the entry from the Startup tab in Task Manager (Windows records this under the `StartupApproved` registry key), respect that: show the setting as off and do not silently re-enable it.

7. Clean shutdown. Handle the Windows end-of-session messages (`WM_QUERYENDSESSION` and `WM_ENDSESSION`) so that on shutdown, restart or sign-out the application flushes buffered samples and closes the monitoring session with an end reason of `shutdown`. Note that Windows 10 Fast Startup makes a normal shutdown behave like a hibernate, so the next start may look like a resume. Record the gap either way.

8. Coverage limits, to be stated in the README and `docs/METRICS.md`. The application can only monitor while the owner is signed in. Time spent shut down, asleep, or at the sign-in screen before login is not covered, and shows up as a recorded gap and never as invented readings.

## 9. Excel and CSV export

The user selects a date range, then exports. Use OpenPyXL.

Worksheets:

1. Summary: monitoring start and end, total duration, total samples, total percentage changes, total anomalies, highest and lowest recorded percentage, average discharge rate, charging and discharging session summary, list of monitoring gaps.
2. Raw Telemetry: timestamp, percentage, charging state, AC status, capacity values, voltage, current (reported or derived, clearly labelled), estimated remaining time, other diagnostic readings.
3. Battery Events: event ID, timestamp, previous %, current %, change, classification, charging state, AC state, elapsed seconds, after-gap flag.
4. Anomalies: anomaly ID, timestamp, previous %, current %, difference, classification, capacity evidence, supporting readings.
5. Charging Sessions: session ID, start, end, start %, end %, duration, AC information.
6. Discharging Sessions: session ID, start, end, start %, end %, duration, observed discharge rate.

Formatting: sensible column widths, frozen header rows, filters, proper date and time formats, conditional formatting highlighting anomalies, native Excel charts (percentage over time, anomalies), clear sheet names. Missing values stay empty or say "Not available". Never replace them with invented values.

Large data: one day at one-second sampling is about 86,400 rows. Excel allows 1,048,576 rows per sheet. Use OpenPyXL write-only mode for the Raw Telemetry sheet when the row count is large, and verify that frozen panes and filters still work. If a range exceeds the sheet limit, split it across continuation sheets or tell the user and point them to the CSV export. Run exports on a worker thread with a progress indicator.

CSV export: one CSV per table for the selected range, UTF-8, ISO timestamps with the offset, NULL as an empty field.


## 10. Logging and error handling

- Python `logging` with a rotating file handler in the log folder, and important entries mirrored to the `application_logs` table.
- Log: startup, shutdown, monitoring start and stop, battery read failures, database errors, notification errors, exports, unexpected exceptions, monitoring interruptions.
- A global exception hook must log unhandled exceptions without killing monitoring.
- The monitor recovers from errors with a controlled retry and backoff. One failed battery read never crashes the application.
- If the database becomes unavailable, keep a bounded in-memory buffer, retry, flush when it returns, and log the situation. If the buffer limit is hit, record that data was lost. Do not silently drop it.


## 11. Project structure

Use clean modular layers. Monitoring logic must be fully separate from UI code.

```
BatteryWatch/
    app/
        main.py
        config/
        core/               shared models, constants, enums
        battery/            reader interface, Windows readers, fake reader for tests
        monitoring/         polling loop, gap and sleep/resume handling
        anomaly_detection/  pure detector and event classification
        database/           connection, writer thread, migrations, backup and recovery
        analytics/          summaries, session building, rates
        charts/
        notifications/
        exports/            excel and csv
        ui/                 windows, widgets, themes
        services/           tray, startup registration, single instance
        utils/
    tests/
    data/
    logs/
    exports/
    docs/
        ARCHITECTURE.md
        DECISIONS.md
        HARDWARE_PROBE_REPORT.md
        METRICS.md
    scripts/
    requirements.txt
    README.md
    PROJECT_PROGRESS.md
    .gitignore
```

The battery reader is an interface. The real Windows reader and a fake reader (for tests only) both implement it. Everything downstream depends on the interface and not on Windows.

`.gitignore` must exclude the virtual environment, `__pycache__`, `data/*.db` and its WAL files, `logs/`, `exports/`, and build output. The database contains personal usage history, so it must never be committed.

Libraries: pick versions that work together on Windows 10 with the installed Python (a Python 3.10 or 3.11 install is the safe choice). Likely set: PySide6 6.x, pyqtgraph 0.13.x, pandas 2.x, openpyxl 3.1.x, pywin32, WMI, pytest, pytest-qt, PyInstaller 6.x. Pin exact versions in `requirements.txt` after confirming they install and the tests pass.


## 12. Testing

Use pytest. Unit tests for the detector and analytics use simulated readings through the fake reader. Integration tests cover the database, the monitor loop, and export.

Percentage sequence cases:

- 100 to 99: normal
- 99 to 98: normal
- 98 to 97: normal
- 97 to 95: anomaly
- 95 to 90: anomaly
- 90 to 91: increase event
- 91 to 95: increase event
- 95 to 95: no percentage event (sample still stored)

Also test:

- AC connected and disconnected
- charging to discharging and discharging to charging
- missing battery information (NULLs stored, no crash, no invented values)
- failed Windows API and WMI calls
- database connection failure and recovery
- application restart and previous session closed correctly
- unexpected shutdown detection and gap recording
- multiple consecutive anomalies, none suppressed
- a drop across a gap is flagged and tagged after-gap
- sleep and resume
- anomaly while charging and while on AC without charging
- capacity change events
- duplicate event prevention
- database integrity check and corruption handling
- backup and restore
- Excel export (all six sheets, formatting, large row counts, empty range)
- CSV export
- notification failure does not stop saving or monitoring
- derived values are NULL when inputs are missing
- startup registration is created, removed and repaired when the executable path changes (use a test registry key, never the real Run key)
- an owner-disabled startup entry is respected and not re-enabled
- an autostart launch shows no window and starts monitoring immediately
- a second instance exits without disturbing the first
- early failed reads at startup are retried and are not stored as events
- end-of-session handling flushes samples and closes the session as `shutdown`

Tests must not touch the real database in the user's data folder.


## 13. Packaging and documentation

- `requirements.txt`, setup instructions, virtual environment steps, dependency install, database initialisation, run command, Windows startup configuration, troubleshooting, and build instructions in `README.md`.
- Build with PyInstaller once all tests pass. Prefer `--onedir` with a windowed (no console) build because it is more reliable with Qt than `--onefile`. Include a build script in `scripts/`.
- The finished application must start without the user opening a terminal, and must start by itself when the owner signs in to Windows (section 8.1). Test the built executable, including tray behaviour, the database location, and a real sign-out and sign-in to confirm it starts minimised with monitoring running.
- `docs/METRICS.md` must state, for this machine, which metrics are reported, which are derived, which are estimated, which are unavailable, and which may be delayed or inaccurate. Base it on the Phase 0 findings, not on assumptions.


## 14. Phases and commit plan

Each phase ends with passing tests, updated docs and a commit. Do not begin a phase until the previous one is committed.

Phase 0: Environment and hardware probe
- Inspect the environment, confirm Python and Git, create the structure, init Git, add `.gitignore`.
- Write a probe script that runs every interface in section 4.1 on this laptop, records which return data, the values returned, response times, and whether administrator rights are needed. The admin-rights result decides which startup method in section 8.1 is used. Save the results in `docs/HARDWARE_PROBE_REPORT.md`.
- Write `docs/ARCHITECTURE.md`, the module plan, the testing strategy, the Windows 10 compatibility assessment and this commit plan.
- Report the probe results to the owner and confirm the metric set before designing the UI around it.
- Commit: initial project structure and probe.

Phase 1: Battery reading and monitoring engine
- Reader interface, Windows readers, fake reader, polling loop, gap and sleep/resume detection.
- Commit: Windows battery monitoring engine.

Phase 2: Database
- Schema, migrations, writer thread, backup and recovery, integrity check.
- Commit: SQLite database implementation.

Phase 3: Event and anomaly detection
- Pure detector, event classification, anomaly context, capacity events, session building.
- Commits: battery event detection; anomaly detection engine.

Phase 4: Logging
- Rotating logs, database log table, global exception hook.
- Commit: application logging.

Phase 5: Dashboard and charts
- Status area, live chart, additional charts, summary cards, event history, themes.
- Commits: live dashboard; chart implementation.

Phase 6: Notifications, tray, startup
- Commits: Windows notifications; system tray integration (including start with Windows, on by default, and single instance).

Phase 7: Export
- Commits: Excel export; CSV export.

Phase 8: Test hardening and packaging
- Fill test gaps, run the full suite, build the executable, test it, finish the README and docs.
- Commits: automated testing; final application packaging.

Before every module, give the pre-module explanation from section 2. After every module, give the report from section 2 and update `PROJECT_PROGRESS.md`.


## 15. Definition of done

The work is finished when all of these are true:

1. The application runs on this Windows 10 laptop and reads real battery data.
2. Raw samples are stored every second, unchanged ones included.
3. Percentage changes are stored as events as soon as they are observed.
4. Any drop of 2 or more percentage points is recorded as an anomaly with full context, and none are suppressed.
5. Live charts, event history and summary cards work without freezing the interface.
6. Excel and CSV exports work for a chosen date range.
7. Anomalies trigger a Windows notification and are saved first.
8. The application runs from the system tray and only the Exit option stops monitoring.
9. Gaps from sleep, shutdown and crashes are recorded and no readings are invented.
10. Backups, integrity checks and corruption handling work.
11. All tests pass, and the Git history shows one real commit per module.
12. The standalone executable works without a terminal and starts by itself when the owner signs in to Windows, minimised to the tray with monitoring already running.
13. The documentation states honestly which metrics this laptop does and does not provide.

The aim is a reliable, evidence-based tool that shows exactly when this Dell XPS 15 7590 reports abnormal battery percentage changes. Accuracy and traceability come before appearance.
