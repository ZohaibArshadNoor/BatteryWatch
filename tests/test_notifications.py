"""Tests for Phase 6 notifications: formatting, save-first ordering, and failure logging."""

from __future__ import annotations

import logging
from pathlib import Path

from app.core.enums import EventType
from app.core.models import BatteryAnomaly, BatteryEvent, BatteryReading
from app.database.queries import BatteryQueryRepository
from app.database.writer import DatabaseWriter
from app.notifications.notifier import AnomalyNotifier, format_anomaly_notification


def test_format_anomaly_notification_matches_spec() -> None:
    anom = BatteryAnomaly(
        ts_utc="2026-12-04T05:05:04.000Z",
        prev_ts_utc="2026-12-04T05:05:03.000Z",
        prev_percent=98,
        curr_percent=95,
        drop_points=3,
        classification=EventType.ABNORMAL_DECREASE.value,
        capacity_evidence="capacity_did_not_move",
    )
    title, body = format_anomaly_notification(anom, tz_offset_min=300)  # UTC+5 -> 10:05:04
    assert title == "BATTERY ANOMALY DETECTED"
    assert "Previous reading: 98%" in body
    assert "Current reading: 95%" in body
    assert "Drop: 3 percentage points" in body
    assert "Time: 10:05:04" in body


def test_notification_failure_does_not_stop_saving_and_is_logged(tmp_path: Path, caplog) -> None:
    db_path = tmp_path / "bw.db"
    backups_dir = tmp_path / "backups"
    writer = DatabaseWriter(db_path, backups_dir=backups_dir)
    writer.start()
    try:
        sid, _ = writer.start_monitoring_session()
        r = BatteryReading(
            ts_utc="2026-12-04T10:05:04.000Z",
            tz_offset_min=0,
            mono_ms=5000,
            percent=90,
            percent_source="Fake",
        )
        ev = BatteryEvent(
            ts_utc=r.ts_utc,
            tz_offset_min=0,
            event_type=EventType.ABNORMAL_DECREASE.value,
            prev_percent=95,
            curr_percent=90,
            change=-5,
        )
        anom = BatteryAnomaly(
            ts_utc=r.ts_utc,
            prev_ts_utc="2026-12-04T10:05:03.000Z",
            prev_percent=95,
            curr_percent=90,
            drop_points=5,
            classification=EventType.ABNORMAL_DECREASE.value,
            capacity_evidence="capacity_unavailable",
        )
        # Save first
        writer.write_event_and_anomaly(sid, r, ev, anom)

        # Then notify with failing sender
        logger = logging.getLogger("test.notifier")
        logger.setLevel(logging.INFO)

        def failing_sender(title: str, body: str) -> None:
            raise RuntimeError("Focus Assist / toast backend failed")

        notifier = AnomalyNotifier(send_fn=failing_sender, logger=logger)
        with caplog.at_level(logging.INFO, logger="test.notifier"):
            sent = notifier.notify_anomaly(anom, tz_offset_min=0)
        assert sent is False
        assert any("Notification failed" in rec.message for rec in caplog.records)
    finally:
        writer.stop()

    repo = BatteryQueryRepository(db_path)
    assert len(repo.get_anomalies()) == 1
