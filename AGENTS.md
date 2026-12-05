# Agent Guidelines (`AGENTS.md`)

Follow these rules whenever modifying or extending the **BatteryWatch** repository.

## 1. Required Reading & Documentation Sync
- Read `BatteryWatch_SPEC.md` and `CONTEXT.md` before planning changes.
- Keep `PROJECT_PROGRESS.md` and `docs/DECISIONS.md` updated when introducing new modules, architectural choices, or dependency changes.
- Preserve hardware accuracy in `docs/METRICS.md` and `README.md`; never claim a hardware metric exists unless verified by `scripts/probe_battery.py` or Windows API inspection.

## 2. Architectural Boundaries
- **Hardware Abstraction (`app/battery/`)**: All Win32, IOCTL, WMI, and `powercfg` access must remain behind `BatteryReader`. Downstream layers depend only on `BatteryReading` and `BatteryStaticInfo`.
- **Pure Detection & Analytics (`app/anomaly_detection/`, `app/analytics/`)**: Keep `detector.py`, `session_tracker.py`, and `summary.py` completely free of Qt, SQLite, and Windows API imports so they remain fast and deterministically unit-testable.
- **Database Threading (`app/database/`)**:
  - All SQLite writes must go through `DatabaseWriter` (single writer thread, WAL mode).
  - UI, analytics, and exports must read exclusively through `BatteryQueryRepository` / `open_readonly_connection`.
  - Never delete a corrupt database; `connection.py` must quarantine it with a timestamped filename and restore from backups when available.
- **Non-Blocking UI (`app/ui/`, `app/charts/`, `app/exports/`)**: Never run hardware polling, blocking SQLite writes, or Excel/CSV generation on the Qt GUI thread.

## 3. Data Honesty & Safety Invariants
- Never fabricate, smooth, or interpolate battery telemetry in production code.
- `FakeBatteryReader` (`app/battery/fake_reader.py`) is strictly for automated tests and must never be wired into `app/main.py` production defaults.
- Store unreadable fields as `None` (`NULL`), display them as `"Not available"`, and export CSV nulls as `""`.
- Always commit anomalies to SQLite **before** dispatching desktop notifications; notification failures must be caught and logged without interrupting persistence.
- Do not relax the strict `>= 2` percentage point drop or `>= 2` percentage point increase (`> 1%`) anomaly rules (`app/anomaly_detection/detector.py`), keep any decrease while `charging=True` flagged as an anomaly (`decrease_while_charging`), and never suppress consecutive anomalies.

## 4. Testing & Isolation Rules
- **Run full suite before every commit**:
  ```powershell
  .\.venv\Scripts\python.exe -m pytest -v
  ```
- Tests **must never** touch `%LOCALAPPDATA%\BatteryWatch\`, `data\batterywatch.db`, or the real Windows `HKCU\Software\Microsoft\Windows\CurrentVersion\Run` key:
  - Pass `tmp_path` for databases, logs, backups, and exports.
  - Pass isolated `HKCU\Software\BatteryWatchTest_<uuid>` registry paths when testing `WindowsStartupManager`.
  - Pass unique `server_name` / `mutex_name` values when testing `SingleInstanceGuard`.
- If testing the packaged EXE (`dist\BatteryWatch\BatteryWatch.exe`), pass `--data-dir <temp_dir>` and clean up any test startup registration afterward (`--remove-startup`).

## 5. Git & Packaging Workflow
- Never use destructive Git commands (`git reset --hard`, `git push --force`, history rewrites).
- Never commit `.venv/`, `data/*.db*`, `logs/*.log`, `exports/*`, `build/`, or `dist/`.
- After passing tests on code changes affecting runtime behavior or dependencies:
  1. Update `requirements.txt` if dependencies changed.
  2. Rebuild the standalone app via `powershell -ExecutionPolicy Bypass -File scripts/build_exe.ps1`.
  3. Stage only relevant files and commit with a clear conventional message (`feat(...)`, `fix(...)`, `docs(...)`, `test(...)`, `build(...)`).
