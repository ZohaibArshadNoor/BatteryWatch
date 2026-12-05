"""Tests for pure anomaly explanations and the Anomaly Explanations UI section."""

from __future__ import annotations

import json
from pathlib import Path

import openpyxl

from app.anomaly_detection.explanation import explain_anomaly
from app.core.enums import CapacityEvidence, EventType, MonitoringState
from app.core.models import BatteryAnomaly, BatteryEvent, BatteryReading
from app.database.writer import DatabaseWriter
from app.exports.excel_export import export_excel_workbook
from app.ui.anomaly_explanations import AnomalyExplanationsWidget
from app.ui.main_window import MainWindow


def test_explain_anomaly_distinguishes_charging_decrease_vs_multi_point_drop() -> None:
    chg_1pt = {
        "id": 7,
        "event_id": 19,
        "prev_percent": 80,
        "curr_percent": 79,
        "drop_points": 1,
        "classification": "decrease_while_charging",
        "capacity_evidence": CapacityEvidence.DID_NOT_MOVE.value,
        "charging": 1,
        "ac_online": 1,
        "elapsed_s": 1.0,
        "after_gap": 0,
        "prev_remaining_mwh": 56000,
        "curr_remaining_mwh": 55950,
        "context_json": json.dumps({"anomaly_reason": "decrease_while_charging"}),
    }
    exp1 = explain_anomaly(chg_1pt)
    assert exp1.trigger_rule == "Decrease while charging (-1%)"
    assert "Anomaly #7 (Event #19)" in exp1.explanation_text
    assert "actively charging" in exp1.explanation_text
    assert "barely changed" in exp1.explanation_text

    drop_gt_1 = {
        "id": 8,
        "event_id": 22,
        "prev_percent": 95,
        "curr_percent": 90,
        "drop_points": 5,
        "classification": EventType.ABNORMAL_DECREASE.value,
        "capacity_evidence": CapacityEvidence.MOVED_WITH_PERCENT.value,
        "charging": 0,
        "ac_online": 0,
        "elapsed_s": 12.0,
        "after_gap": 1,
        "prev_remaining_mwh": 66500,
        "curr_remaining_mwh": 63000,
        "context_json": json.dumps({"anomaly_reason": "drop_ge_2_points", "gap_duration_s": 12.0}),
    }
    exp2 = explain_anomaly(drop_gt_1)
    assert exp2.trigger_rule == "Drop > 1% (-5%)"
    assert "Anomaly #8 (Event #22)" in exp2.explanation_text
    assert "monitoring gap (12.0s)" in exp2.explanation_text

    chg_multi = {
        "id": 9,
        "event_id": 25,
        "prev_percent": 60,
        "curr_percent": 57,
        "drop_points": 3,
        "classification": EventType.ABNORMAL_DECREASE.value,
        "capacity_evidence": CapacityEvidence.UNAVAILABLE.value,
        "charging": 1,
        "ac_online": 1,
        "elapsed_s": 2.0,
        "after_gap": 0,
    }
    exp3 = explain_anomaly(chg_multi)
    assert exp3.trigger_rule == "Drop > 1% while charging (-3%)"
    assert "unavailable" in exp3.explanation_text.lower()

    inc_jump = {
        "id": 10,
        "event_id": 28,
        "prev_percent": 51,
        "curr_percent": 55,
        "drop_points": -4,
        "classification": EventType.ABNORMAL_INCREASE.value,
        "capacity_evidence": CapacityEvidence.DID_NOT_MOVE.value,
        "charging": 1,
        "ac_online": 1,
        "elapsed_s": 1.0,
        "after_gap": 0,
        "prev_remaining_mwh": 35700,
        "curr_remaining_mwh": 35750,
    }
    exp4 = explain_anomaly(inc_jump)
    assert exp4.trigger_rule == "Increase > 1% while charging (+4%)"
    assert "Anomaly #10 (Event #28)" in exp4.explanation_text
    assert "jumped upward" in exp4.explanation_text


def test_anomaly_explanations_widget_filters_and_preserves_selection(qtbot) -> None:
    widget = AnomalyExplanationsWidget()
    qtbot.addWidget(widget)

    rows = [
        {
            "id": 1,
            "event_id": 10,
            "ts_utc": "2026-12-05T10:00:01.000Z",
            "prev_percent": 80,
            "curr_percent": 79,
            "drop_points": 1,
            "classification": "decrease_while_charging",
            "capacity_evidence": CapacityEvidence.DID_NOT_MOVE.value,
            "charging": 1,
            "ac_online": 1,
            "elapsed_s": 1.0,
            "after_gap": 0,
            "prev_remaining_mwh": 56000,
            "curr_remaining_mwh": 55980,
            "prev_full_charge_mwh": 73690,
            "curr_full_charge_mwh": 73690,
            "voltage_mv": 12500,
            "rate_mw": 25000,
        },
        {
            "id": 2,
            "event_id": 14,
            "ts_utc": "2026-12-05T10:05:00.000Z",
            "prev_percent": 79,
            "curr_percent": 74,
            "drop_points": 5,
            "classification": EventType.ABNORMAL_DECREASE.value,
            "capacity_evidence": CapacityEvidence.MOVED_WITH_PERCENT.value,
            "charging": 0,
            "ac_online": 0,
            "elapsed_s": 1.0,
            "after_gap": 0,
            "prev_remaining_mwh": 55980,
            "curr_remaining_mwh": 52400,
            "prev_full_charge_mwh": 73690,
            "curr_full_charge_mwh": 73690,
            "voltage_mv": 11900,
            "rate_mw": -14000,
        },
    ]

    widget.set_anomalies(rows)
    assert widget.table.rowCount() == 2

    # Find row for Anomaly #2, select it, and verify refresh preserves selection on Anomaly #2
    row_for_2 = next(
        r for r in range(widget.table.rowCount()) if widget.table.item(r, 0).text() == "2"
    )
    widget.table.selectRow(row_for_2)
    assert "Anomaly #2 (Event #14)" in widget.detail_title.text()
    widget.set_anomalies(rows)
    assert "Anomaly #2 (Event #14)" in widget.detail_title.text()

    # Filter to charging decreases
    idx = widget.rule_combo.findData("charging_decrease")
    widget.rule_combo.setCurrentIndex(idx)
    assert widget.table.rowCount() == 1
    assert "Anomaly #1 (Event #10)" in widget.detail_title.text()

    # MainWindow hosts the Anomaly Explanations tab
    win = MainWindow(hide_on_close=False)
    qtbot.addWidget(win)
    win.update_dashboard(
        latest_sample=None,
        monitoring_state=MonitoringState.RUNNING,
        summary=None,
        samples=[],
        events=[],
        anomalies=rows,
        charging_sessions=[],
        discharging_sessions=[],
    )
    assert win.anomaly_explanations.table.rowCount() == 2


def test_excel_export_includes_explanation_column(tmp_path: Path) -> None:
    db_path = tmp_path / "bw.db"
    backups_dir = tmp_path / "backups"
    writer = DatabaseWriter(db_path, backups_dir=backups_dir)
    writer.start()
    try:
        sid, _ = writer.start_monitoring_session()
        r = BatteryReading(
            ts_utc="2026-12-05T10:00:01.000Z",
            tz_offset_min=300,
            mono_ms=1000,
            percent=79,
            ac_online=True,
            charging=True,
            discharging=False,
        )
        ev = BatteryEvent(
            ts_utc=r.ts_utc,
            tz_offset_min=300,
            event_type=EventType.ABNORMAL_DECREASE.value,
            prev_percent=80,
            curr_percent=79,
            change=-1,
            charging=True,
            ac_online=True,
            elapsed_s=1.0,
        )
        anom = BatteryAnomaly(
            ts_utc=r.ts_utc,
            prev_ts_utc="2026-12-05T10:00:00.000Z",
            prev_percent=80,
            curr_percent=79,
            drop_points=1,
            classification="decrease_while_charging",
            capacity_evidence=CapacityEvidence.UNAVAILABLE.value,
            charging=True,
            ac_online=True,
            elapsed_s=1.0,
        )
        writer.write_event_and_anomaly(sid, r, ev, anom)
        writer.end_monitoring_session(sid)
    finally:
        writer.stop()

    out_xlsx = tmp_path / "report.xlsx"
    export_excel_workbook(db_path, out_xlsx)
    wb = openpyxl.load_workbook(out_xlsx)
    ws = wb["Anomalies"]
    assert ws.cell(row=1, column=18).value == "Explanation"
    exp_val = str(ws.cell(row=2, column=18).value)
    assert "Anomaly #1" in exp_val
    assert "actively charging" in exp_val
