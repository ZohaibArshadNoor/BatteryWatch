"""Tests for Phase 2: SQLite schema, migrations, writer thread, backups, and corruption recovery."""

from __future__ import annotations

from pathlib import Path
import sqlite3

import pytest

from app.core.enums import EventType, GapCause, SessionEndReason
from app.core.models import BatteryAnomaly, BatteryEvent, BatteryReading
from app.database.connection import (
    check_integrity,
    create_backup,
    initialize_database_with_recovery,
    list_backups,
    open_readonly_connection,
    open_write_connection,
)
from app.database.queries import BatteryQueryRepository
from app.database.writer import DatabaseWriter


def _sample(ts: str, mono_ms: int, pct: int) -> BatteryReading:
    return BatteryReading(
        ts_utc=ts,
        tz_offset_min=300,
        mono_ms=mono_ms,
        percent=pct,
        percent_source="Fake",
        ac_online=False,
        charging=False,
        discharging=True,
        remaining_mwh=pct * 700,
        full_charge_mwh=70000,
        design_mwh=91200,
        derived_percent=float(pct),
        voltage_mv=11800,
        rate_mw=-12000,
    )


def test_migrations_wal_mode_and_startup_backup(tmp_path: Path) -> None:
    db_path = tmp_path / "data" / "batterywatch.db"
    backups_dir = tmp_path / "data" / "backups"

    res = initialize_database_with_recovery(db_path, backups_dir)
    assert res.integrity_ok is True
    assert res.schema_version == 1
    assert res.backup_created is not None and res.backup_created.exists()

    conn = open_write_connection(db_path)
    try:
        mode = conn.execute("PRAGMA journal_mode;").fetchone()[0]
        assert str(mode).lower() == "wal"
    finally:
        conn.close()


def test_crash_detection_closes_previous_session_and_records_gap(tmp_path: Path) -> None:
    db_path = tmp_path / "bw.db"
    backups_dir = tmp_path / "backups"

    writer = DatabaseWriter(db_path, backups_dir=backups_dir, flush_interval_s=0.5)
    writer.start()
    try:
        sid1, gap1 = writer.start_monitoring_session(start_utc="2026-12-04T09:59:50.000Z", tz_offset_min=300)
        assert gap1 is None
        writer.enqueue_sample(sid1, _sample("2026-12-04T10:00:00.000Z", 1000, 95))
        writer.flush()
    finally:
        # Stop without calling end_monitoring_session -> simulates unexpected crash / power loss
        writer.stop()

    writer2 = DatabaseWriter(db_path, backups_dir=backups_dir)
    writer2.start()
    try:
        sid2, gap2 = writer2.start_monitoring_session(start_utc="2026-12-04T10:05:00.000Z", tz_offset_min=300)
        assert sid2 > sid1
        assert gap2 is not None
        assert gap2.cause == GapCause.CRASH.value
        assert gap2.duration_s == pytest.approx(300.0, abs=0.1)
        writer2.end_monitoring_session(sid2, end_reason=SessionEndReason.CLEAN_EXIT.value)
    finally:
        writer2.stop()

    repo = BatteryQueryRepository(db_path)
    sessions = repo.get_sessions()
    assert sessions[0]["end_reason"] == SessionEndReason.CRASH_DETECTED.value
    assert sessions[1]["end_reason"] == SessionEndReason.CLEAN_EXIT.value


def test_duplicate_event_prevention_and_anomaly_fk(tmp_path: Path) -> None:
    db_path = tmp_path / "bw.db"
    backups_dir = tmp_path / "backups"

    writer = DatabaseWriter(db_path, backups_dir=backups_dir)
    writer.start()
    try:
        sid, _ = writer.start_monitoring_session()
        r = _sample("2026-12-04T10:00:05.000Z", 5000, 90)
        ev1 = BatteryEvent(
            ts_utc=r.ts_utc,
            tz_offset_min=300,
            event_type=EventType.ABNORMAL_DECREASE.value,
            prev_percent=95,
            curr_percent=90,
            change=-5,
        )
        anom = BatteryAnomaly(
            ts_utc=r.ts_utc,
            prev_ts_utc="2026-12-04T10:00:04.000Z",
            prev_percent=95,
            curr_percent=90,
            drop_points=5,
            classification=EventType.ABNORMAL_DECREASE.value,
            capacity_evidence="capacity_did_not_move",
        )
        ev_id = writer.write_event_and_anomaly(sid, r, ev1, anom)
        assert ev_id > 0

        # Inserting duplicate event for the exact same sample_id and event_type is ignored by UNIQUE constraint
        sample_id = BatteryQueryRepository(db_path).get_latest_sample()["id"]
        ev_dup = BatteryEvent(
            ts_utc=r.ts_utc,
            tz_offset_min=300,
            event_type=EventType.ABNORMAL_DECREASE.value,
            prev_percent=95,
            curr_percent=90,
            change=-5,
            sample_id=sample_id,
        )
        ev_id2 = writer.write_event_and_anomaly(sid, None, ev_dup, None)
        assert ev_id2 == ev_id
    finally:
        writer.stop()

    repo = BatteryQueryRepository(db_path)
    assert len(repo.get_events()) == 1
    assert len(repo.get_anomalies()) == 1


def test_corruption_quarantine_and_restore_from_backup(tmp_path: Path) -> None:
    db_path = tmp_path / "bw.db"
    backups_dir = tmp_path / "backups"

    writer = DatabaseWriter(db_path, backups_dir=backups_dir)
    writer.start()
    try:
        sid, _ = writer.start_monitoring_session()
        writer.enqueue_sample(sid, _sample("2026-12-04T10:00:00.000Z", 1000, 99))
        writer.flush()
        writer.end_monitoring_session(sid, end_reason=SessionEndReason.CLEAN_EXIT.value)
        backup_file = writer.create_manual_backup()
        assert backup_file is not None and Path(backup_file).exists()
    finally:
        writer.stop()

    # Corrupt the primary DB file
    db_path.write_bytes(b"NOT A VALID SQLITE FILE CORRUPT DATA" * 50)
    ok, _ = check_integrity(db_path)
    assert ok is False

    res = initialize_database_with_recovery(db_path, backups_dir)
    assert res.integrity_ok is False
    assert res.quarantined_path is not None and res.quarantined_path.exists()
    assert res.restored_from_backup is not None
    assert "restored from backup" in (res.user_notice or "")

    repo = BatteryQueryRepository(db_path)
    assert len(repo.get_samples()) == 1


def test_backup_pruning_keeps_recent_backups(tmp_path: Path) -> None:
    db_path = tmp_path / "bw.db"
    backups_dir = tmp_path / "backups"
    initialize_database_with_recovery(db_path, backups_dir, max_backups=3)
    for _ in range(4):
        create_backup(db_path, backups_dir, max_backups=3)
    assert len(list_backups(backups_dir, db_stem="bw")) == 3


def test_db_failure_buffers_in_memory_and_recovers(tmp_path: Path) -> None:
    db_path = tmp_path / "bw.db"
    backups_dir = tmp_path / "backups"

    logs: list[tuple[str, str, str]] = []
    writer = DatabaseWriter(
        db_path,
        backups_dir=backups_dir,
        flush_interval_s=0.5,
        max_buffer_samples=3,
        on_log=lambda l, m, msg: logs.append((l, m, msg)),
    )
    writer.start()
    try:
        sid, _ = writer.start_monitoring_session()
        # Simulate temporary unavailability by swapping the internal connection with a failing mock
        real_conn = writer._conn

        class _FailingConn:
            def execute(self, *args, **kwargs):
                raise sqlite3.OperationalError("simulated disk unavailable")

            def rollback(self):
                pass

        writer._conn = _FailingConn()  # type: ignore[assignment]
        for i in range(5):
            writer.enqueue_sample(sid, _sample(f"2026-12-04T10:00:0{i}.000Z", 1000 + i * 1000, 90 - i))
        with pytest.raises(sqlite3.OperationalError):
            writer.flush()

        # Restore working connection and flush remaining buffered samples
        writer._conn = real_conn
        writer.flush()
        writer.end_monitoring_session(sid)
    finally:
        writer.stop()

    assert writer.dropped_sample_count == 2  # 5 queued with max_buffer=3 -> 2 oldest dropped
    repo = BatteryQueryRepository(db_path)
    assert len(repo.get_samples()) == 3
    assert any("Write buffer limit" in msg for _, _, msg in logs)


def test_readonly_connection_blocks_writes(tmp_path: Path) -> None:
    db_path = tmp_path / "bw.db"
    backups_dir = tmp_path / "backups"
    initialize_database_with_recovery(db_path, backups_dir)

    ro = open_readonly_connection(db_path)
    try:
        with pytest.raises(sqlite3.OperationalError):
            ro.execute("INSERT INTO application_settings (key, value, updated_utc) VALUES ('x', 'y', 'z')")
    finally:
        ro.close()
