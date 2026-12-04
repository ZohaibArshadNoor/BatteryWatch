"""Tests for Phase 3 part 2: session tracking, analytics summary, and monitor->detector->DB pipeline."""

from __future__ import annotations

from pathlib import Path

import pytest

from app.analytics.summary import compute_battery_health_pct, compute_dashboard_summary
from app.anomaly_detection.detector import BatteryEventDetector
from app.anomaly_detection.session_tracker import PowerSessionTracker
from app.battery.fake_reader import FakeBatteryReader
from app.core.enums import SessionEndReason
from app.core.models import BatteryReading, compute_derived_percent
from app.database.queries import BatteryQueryRepository
from app.database.writer import DatabaseWriter
from app.monitoring.monitor import BatteryMonitor


def _sample(sec: int, pct: int, *, ac: bool, chg: bool, rem: int, fcc: int = 73690) -> BatteryReading:
    ts = f"2026-12-04T12:{sec // 60:02d}:{sec % 60:02d}.000Z"
    return BatteryReading(
        ts_utc=ts,
        tz_offset_min=0,
        mono_ms=1000 + sec * 1000,
        percent=pct,
        percent_source="Fake",
        ac_online=ac,
        charging=chg,
        discharging=not chg and not ac,
        remaining_mwh=rem,
        full_charge_mwh=fcc,
        design_mwh=91200,
        derived_percent=compute_derived_percent(rem, fcc),
        voltage_mv=12000,
        rate_mw=30000 if chg else -15000,
    )


def test_session_tracker_splits_discharging_and_charging_sessions() -> None:
    tracker = PowerSessionTracker()

    # Discharging from 90% to 84% over 1800s -> 12.0 %/hr
    c0, o0 = tracker.process(_sample(0, 90, ac=False, chg=False, rem=66000))
    assert c0 is None and o0 is not None and o0.kind == "discharging"

    c1, o1 = tracker.process(_sample(1800, 84, ac=True, chg=True, rem=61900))
    assert c1 is not None
    assert c1.kind == "discharging"
    assert c1.duration_s == pytest.approx(1800.0, abs=0.1)
    assert c1.observed_rate_pct_per_hour == pytest.approx(12.0, abs=0.01)
    assert o1 is not None and o1.kind == "charging"

    closed_end = tracker.force_close("2026-12-04T12:40:00.000Z", 2401000, 92, "clean_exit")
    assert closed_end is not None and closed_end.kind == "charging"
    assert closed_end.end_percent == 92


def test_dashboard_summary_returns_none_when_empty_or_uncomputable() -> None:
    assert compute_battery_health_pct(None, 91200) is None
    assert compute_battery_health_pct(73690, 0) is None
    assert compute_battery_health_pct(73690, 91200) == pytest.approx(80.8, abs=0.01)

    empty = compute_dashboard_summary([], [], [], [], [])
    assert empty.total_samples == 0
    assert empty.total_monitoring_duration_s is None
    assert empty.total_decreases is None
    assert empty.fastest_observed_decrease_pts is None
    assert empty.average_discharge_rate_pct_per_hr is None
    assert empty.battery_health_pct is None


def test_end_to_end_pipeline_fake_reader_to_sqlite(tmp_path: Path) -> None:
    db_path = tmp_path / "bw.db"
    backups_dir = tmp_path / "backups"
    writer = DatabaseWriter(db_path, backups_dir=backups_dir, flush_interval_s=0.2)
    writer.start()

    try:
        sid, _ = writer.start_monitoring_session(start_utc="2026-12-04T12:00:00.000Z", tz_offset_min=0)
        detector = BatteryEventDetector()
        tracker = PowerSessionTracker()

        readings = [
            _sample(0, 100, ac=False, chg=False, rem=73690),
            _sample(1, 99, ac=False, chg=False, rem=72950),
            _sample(2, 94, ac=False, chg=False, rem=72900),  # 5-pt anomaly, capacity did not move
            _sample(3, 94, ac=True, chg=True, rem=72910),    # plugged in
        ]
        reader = FakeBatteryReader(readings)

        def on_sample(reading: BatteryReading, after_gap: bool, gap) -> None:
            if gap is not None:
                writer.write_gap(sid, gap)
            det = detector.process(reading, after_gap=after_gap, gap_duration_s=gap.duration_s if gap else None)
            if det.events:
                for idx, ev in enumerate(det.events):
                    writer.write_event_and_anomaly(
                        sid,
                        reading if idx == 0 else None,
                        ev,
                        det.anomaly if ev.event_type == "abnormal_decrease" else None,
                    )
            else:
                writer.enqueue_sample(sid, reading)

            closed, opened = tracker.process(reading, after_gap=after_gap)
            if closed is not None and closed.db_id is not None:
                if closed.kind == "charging":
                    writer.close_charging_session(closed.db_id, closed.end_utc, closed.end_percent, closed.duration_s, closed.end_reason)
                else:
                    writer.close_discharging_session(
                        closed.db_id, closed.end_utc, closed.end_percent, closed.duration_s, closed.observed_rate_pct_per_hour, closed.end_reason
                    )
            if opened is not None:
                if opened.kind == "charging":
                    cid = writer.open_charging_session(sid, opened.start_utc, opened.start_percent, opened.ac_info)
                    tracker.set_active_db_id(cid)
                else:
                    did = writer.open_discharging_session(sid, opened.start_utc, opened.start_percent)
                    tracker.set_active_db_id(did)

        monitor = BatteryMonitor(reader=reader, on_sample=on_sample)
        for _ in range(len(readings)):
            monitor.poll_once()

        writer.end_monitoring_session(sid, end_reason=SessionEndReason.CLEAN_EXIT.value)
    finally:
        writer.stop()

    repo = BatteryQueryRepository(db_path)
    samples = repo.get_samples()
    events = repo.get_events()
    anomalies = repo.get_anomalies()
    dis_sessions = repo.get_discharging_sessions()
    chg_sessions = repo.get_charging_sessions()

    assert len(samples) == 4
    assert len(anomalies) == 1
    assert anomalies[0]["drop_points"] == 5
    assert anomalies[0]["capacity_evidence"] == "capacity_did_not_move"
    assert len(dis_sessions) == 1
    assert len(chg_sessions) == 1
    assert any(e["event_type"] == "normal_decrease" for e in events)
    assert any(e["event_type"] == "abnormal_decrease" for e in events)
    assert any(e["event_type"] == "ac_change" for e in events)
