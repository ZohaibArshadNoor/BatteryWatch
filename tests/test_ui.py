"""Tests for Phase 5: UI dashboard, summary cards, NULL honesty, event filtering, and themes."""

from __future__ import annotations

from PySide6 import QtGui

from app.analytics.summary import DashboardSummary
from app.core.enums import EventType, MonitoringState, NOT_AVAILABLE_TEXT
from app.ui.event_history import EventHistoryWidget
from app.ui.main_window import MainWindow


def test_main_window_displays_not_available_for_missing_metrics(qtbot) -> None:
    win = MainWindow(hide_on_close=False)
    qtbot.addWidget(win)

    summary = DashboardSummary(
        total_monitoring_duration_s=None,
        total_samples=0,
        total_decreases=None,
        total_increases=None,
        total_anomalies=0,
        fastest_observed_decrease_pts=None,
        average_discharge_rate_pct_per_hr=None,
        total_charging_sessions=0,
        total_discharging_sessions=0,
        highest_percent=None,
        lowest_percent=None,
        battery_health_pct=None,
    )
    win.update_dashboard(
        latest_sample=None,
        monitoring_state=MonitoringState.RUNNING,
        summary=summary,
        samples=[],
        events=[],
        anomalies=[],
        charging_sessions=[],
        discharging_sessions=[],
    )

    assert win._status_labels["percent"].text() == NOT_AVAILABLE_TEXT
    assert win._status_labels["health"].text() == NOT_AVAILABLE_TEXT
    assert win._status_labels["est_runtime"].text() == NOT_AVAILABLE_TEXT
    assert win._summary_labels["duration"].text() == NOT_AVAILABLE_TEXT
    assert win._summary_labels["avg_rate"].text() == NOT_AVAILABLE_TEXT


def test_main_window_updates_real_values_and_theme_toggle(qtbot) -> None:
    win = MainWindow(hide_on_close=True)
    qtbot.addWidget(win)

    sample = {
        "ts_utc": "2026-12-04T10:00:00.000Z",
        "percent": 90,
        "derived_percent": 89.5,
        "ac_online": 0,
        "charging": 0,
        "discharging": 1,
        "remaining_mwh": 65952,
        "full_charge_mwh": 73690,
        "design_mwh": 91200,
        "voltage_mv": 11850,
        "rate_mw": -14500,
        "est_runtime_sec": 7200,
    }
    win.update_dashboard(
        latest_sample=sample,
        monitoring_state=MonitoringState.RUNNING,
        summary=None,
        samples=[sample],
        events=[],
        anomalies=[],
        charging_sessions=[],
        discharging_sessions=[],
    )
    assert "90%" in win._status_labels["percent"].text()
    assert win._status_labels["power_state"].text() == "Discharging"
    assert "80.80%" in win._status_labels["health"].text()

    win.apply_theme(False)
    assert win._dark_theme is False
    assert "Dark Theme" in win.theme_btn.text()

    # Closing hides to tray rather than quitting when hide_on_close=True
    win.show()
    ev = QtGui.QCloseEvent()
    win.closeEvent(ev)
    assert ev.isAccepted() is False
    assert win.isVisible() is False


def test_event_history_filters_and_after_gap_and_evidence(qtbot) -> None:
    widget = EventHistoryWidget()
    qtbot.addWidget(widget)

    events = [
        {
            "id": 1,
            "ts_utc": "2026-12-04T10:00:01.000Z",
            "tz_offset_min": 0,
            "event_type": EventType.NORMAL_DECREASE.value,
            "prev_percent": 99,
            "curr_percent": 98,
            "change": -1,
            "charging": 0,
            "ac_online": 0,
            "after_gap": 0,
            "capacity_evidence": None,
        },
        {
            "id": 2,
            "ts_utc": "2026-12-04T10:05:00.000Z",
            "tz_offset_min": 0,
            "event_type": EventType.ABNORMAL_DECREASE.value,
            "prev_percent": 98,
            "curr_percent": 91,
            "change": -7,
            "charging": 0,
            "ac_online": 0,
            "after_gap": 1,
            "capacity_evidence": "capacity_did_not_move",
        },
    ]
    widget.set_events(events)
    assert widget.table.rowCount() == 2

    widget.after_gap_checkbox.setChecked(True)
    assert widget.table.rowCount() == 1
    assert widget.table.item(0, 0).text() == "2"

    widget.after_gap_checkbox.setChecked(False)
    idx = widget.evidence_combo.findData("capacity_did_not_move")
    widget.evidence_combo.setCurrentIndex(idx)
    assert widget.table.rowCount() == 1
