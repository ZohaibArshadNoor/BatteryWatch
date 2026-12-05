# Project Progress

## Current Phase: Complete (All Phases 0–8 Done)

| Phase | Module / Scope | Status | Commit | Notes |
| --- | --- | --- | --- | --- |
| Phase 0 | Initial structure and `.gitignore` | Done | `88b2863` | Folder tree, local git init, initial docs |
| Phase 0 | Hardware probe, `ARCHITECTURE.md`, `METRICS.md` | Done | `de9954e` | Probed all 5 interfaces on XPS 15 7590; no admin rights needed |
| Phase 1 | Battery reading and monitoring engine | Done | `b44798a`, `8ecaec5` | `app/core/`, `app/config/`, `app/battery/`, `app/monitoring/` |
| Phase 2 | SQLite database | Done | `308cbe1` | `app/database/` (migrations, WAL, writer thread, integrity/recovery, backups, queries) |
| Phase 3 | Event and anomaly detection | Done | `68290ec`, `732de8a` | Pure event/anomaly detector, session tracker, analytics summary |
| Phase 4 | Logging | Done | `616c411` | Rotating file logger, SQLite `application_logs` sink, global exception hooks |
| Phase 5 | Dashboard and charts | Done | `64bddd9` | PySide6 dark/light dashboard, live & 5 analysis PyQtGraph charts, Event History filters/sort |
| Phase 6 | Notifications, tray, startup | Done | `2e5d69d`, `546502c`, `a6f7c3e` | Anomaly tray notifications, system tray controller, single-instance lock, HKCU Run startup & StartupApproved check, WM_ENDSESSION |
| Phase 7 | Export (Excel and CSV) | Done | `217d650`, `8023f92`, `71e5620` | OpenPyXL 6-sheet workbook (write-only large telemetry, continuation sheets, charts, formatting), UTF-8 CSV bundle, background export dialog |
| Phase 8 | Test hardening and packaging | Done | `f00e799`, `06272e1` | End-to-end integration tests (42/42 passing), pinned `requirements.txt`, PyInstaller `--onedir --windowed` EXE verified on live hardware, complete `README.md` |
| Post-8 | Charging decrease anomaly rule | Done | `9b3da4c`, `4012c87` | Any percentage decrease (including `-1` pt) while `charging=True` now flags as an anomaly (`decrease_while_charging`), `build_exe.ps1` staged in `%TEMP%` |
| Post-8 | Anomaly Explanations section | Done | `da134ac` | Pure `explain_anomaly()` formatter, dedicated `Anomaly Explanations` master-detail tab with Anomaly ID + rule/capacity/gap narrative, Excel `Explanation` column |
| Post-8 | Increase > 1% anomaly rule | Done | `678b5f2` | Any increase `>= 2` percentage points (`> 1%`) now flags as `abnormal_increase` anomaly across detector, UI, charts, notifications, and exports |
| Post-8 | Restart history persistence | Done | Pending commit | Event History, Anomaly Explanations, and Gaps & Logs always show full persisted history across restarts; detector seeds last valid sample on startup |
