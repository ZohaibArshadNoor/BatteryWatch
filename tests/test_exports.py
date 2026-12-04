"""Tests for Phase 7: Excel 6-sheet export, write-only continuation sheets, empty range, and CSV export."""

from __future__ import annotations

import csv
from pathlib import Path

import openpyxl

from app.core.enums import EventType
from app.core.models import BatteryAnomaly, BatteryEvent, BatteryReading
from app.database.writer import DatabaseWriter
from app.exports.csv_export import export_csv_bundle
from app.exports.excel_export import export_excel_workbook


def _seed_sample_db(db_path: Path, backups_dir: Path, sample_count: int = 5) -> None:
    writer = DatabaseWriter(db_path, backups_dir=backups_dir)
    writer.start()
    try:
        sid, _ = writer.start_monitoring_session()
        for i in range(sample_count):
            pct = max(10, 98 - i)
            r = BatteryReading(
                ts_utc=f"2026-12-04T10:00:{i:02d}.000Z",
                tz_offset_min=300,
                mono_ms=1000 + i * 1000,
                percent=pct,
                percent_source="GetSystemPowerStatus",
                ac_online=False,
                charging=False,
                discharging=True,
                remaining_mwh=pct * 700,
                full_charge_mwh=73690,
                design_mwh=91200,
                derived_percent=round((pct * 700 / 73690) * 100.0, 2),
                voltage_mv=11800,
                rate_mw=-14000,
                current_ma_derived=None if i == 0 else -1186.44,
                est_runtime_sec=None,
            )
            if i == 2:
                ev = BatteryEvent(
                    ts_utc=r.ts_utc,
                    tz_offset_min=300,
                    event_type=EventType.ABNORMAL_DECREASE.value,
                    prev_percent=98,
                    curr_percent=95,
                    change=-3,
                    charging=False,
                    ac_online=False,
                    elapsed_s=1.0,
                )
                anom = BatteryAnomaly(
                    ts_utc=r.ts_utc,
                    prev_ts_utc="2026-12-04T10:00:01.000Z",
                    prev_percent=98,
                    curr_percent=95,
                    drop_points=3,
                    classification=EventType.ABNORMAL_DECREASE.value,
                    capacity_evidence="capacity_did_not_move",
                    charging=False,
                    ac_online=False,
                    elapsed_s=1.0,
                )
                writer.write_event_and_anomaly(sid, r, ev, anom)
            else:
                writer.enqueue_sample(sid, r)
        writer.flush()
        cs_id = writer.open_charging_session(sid, "2026-12-04T09:00:00.000Z", 50, "AC")
        writer.close_charging_session(cs_id, "2026-12-04T09:30:00.000Z", 98, 1800.0, "unplugged")
        ds_id = writer.open_discharging_session(sid, "2026-12-04T10:00:00.000Z", 98)
        writer.close_discharging_session(ds_id, "2026-12-04T10:00:04.000Z", 94, 4.0, 3600.0, "end")
        writer.end_monitoring_session(sid)
    finally:
        writer.stop()


def test_excel_export_six_sheets_formatting_and_charts(tmp_path: Path) -> None:
    db_path = tmp_path / "bw.db"
    backups_dir = tmp_path / "backups"
    _seed_sample_db(db_path, backups_dir, sample_count=5)

    out_xlsx = tmp_path / "exports" / "report.xlsx"
    progress_events: list[int] = []
    export_excel_workbook(
        db_path,
        out_xlsx,
        on_progress=lambda pct, msg: progress_events.append(pct),
    )
    assert out_xlsx.exists()
    assert progress_events[-1] == 100

    wb = openpyxl.load_workbook(out_xlsx)
    assert wb.sheetnames == [
        "Summary",
        "Raw Telemetry",
        "Battery Events",
        "Anomalies",
        "Charging Sessions",
        "Discharging Sessions",
    ]
    assert wb["Raw Telemetry"].freeze_panes == "A2"
    assert wb["Raw Telemetry"].auto_filter.ref is not None
    assert len(wb["Summary"]._charts) == 2
    # Missing est_runtime_sec stays empty rather than invented 0
    assert wb["Raw Telemetry"].cell(row=2, column=15).value is None


def test_excel_export_write_only_and_continuation_sheets_and_empty_range(tmp_path: Path) -> None:
    db_path = tmp_path / "bw.db"
    backups_dir = tmp_path / "backups"
    _seed_sample_db(db_path, backups_dir, sample_count=7)

    # Trigger write-only mode and sheet splitting with small test thresholds
    split_xlsx = tmp_path / "exports" / "split.xlsx"
    export_excel_workbook(
        db_path,
        split_xlsx,
        write_only_threshold=3,
        max_rows_per_sheet=4,
    )
    wb = openpyxl.load_workbook(split_xlsx)
    assert "Raw Telemetry" in wb.sheetnames
    assert "Raw Telemetry (2)" in wb.sheetnames
    assert wb["Raw Telemetry"].freeze_panes == "A2"
    assert wb["Raw Telemetry"].auto_filter.ref is not None
    assert wb["Raw Telemetry"].max_row == 5  # 1 header + 4 rows
    assert wb["Raw Telemetry (2)"].max_row == 4  # 1 header + 3 rows

    # Empty date range
    empty_xlsx = tmp_path / "exports" / "empty.xlsx"
    export_excel_workbook(
        db_path,
        empty_xlsx,
        start_utc="2027-01-01T00:00:00.000Z",
        end_utc="2027-01-02T00:00:00.000Z",
    )
    wb_empty = openpyxl.load_workbook(empty_xlsx)
    assert wb_empty["Raw Telemetry"].max_row == 1
    assert wb_empty["Summary"].cell(row=2, column=2).value == "Not available"


def test_csv_export_utf8_iso_offset_and_empty_nulls(tmp_path: Path) -> None:
    db_path = tmp_path / "bw.db"
    backups_dir = tmp_path / "backups"
    _seed_sample_db(db_path, backups_dir, sample_count=3)

    out_dir = tmp_path / "csv_out"
    files = export_csv_bundle(db_path, out_dir)
    assert set(files.keys()) == {
        "battery_samples",
        "battery_events",
        "battery_anomalies",
        "charging_sessions",
        "discharging_sessions",
        "monitoring_gaps",
    }
    with open(files["battery_samples"], "r", encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh))
    assert len(rows) == 3
    assert rows[0]["ts_local_iso"].endswith("+05:00")
    assert rows[0]["est_runtime_sec"] == ""  # NULL exported as empty field
    assert rows[0]["current_ma_derived"] == ""


def test_export_worker_runs_off_main_thread(tmp_path: Path, qtbot) -> None:
    from app.exports.worker import ExportWorker

    db_path = tmp_path / "bw.db"
    backups_dir = tmp_path / "backups"
    _seed_sample_db(db_path, backups_dir, sample_count=4)

    out_dir = tmp_path / "worker_out"
    worker = ExportWorker(db_path=db_path, output_dir=out_dir, export_excel=True, export_csv=True)
    with qtbot.waitSignal(worker.finished_ok, timeout=5000) as sig:
        worker.start()
    worker.wait(2000)
    outputs = sig.args[0]
    assert len(outputs) == 7  # 1 xlsx + 6 csv files
    assert all(Path(p).exists() for p in outputs)
