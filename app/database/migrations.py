"""SQLite schema versioning and forward migrations for BatteryWatch."""

from __future__ import annotations

import sqlite3
from typing import Callable

from app.core.models import utc_now_iso


MigrationFn = Callable[[sqlite3.Connection], None]


def _migrate_v1(conn: sqlite3.Connection) -> None:
    """Create initial v1 BatteryWatch schema per specification section 6."""
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS schema_version (
            version INTEGER PRIMARY KEY,
            applied_utc TEXT NOT NULL,
            description TEXT
        );

        CREATE TABLE IF NOT EXISTS monitoring_sessions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            start_utc TEXT NOT NULL,
            end_utc TEXT,
            end_reason TEXT,
            tz_offset_min INTEGER NOT NULL,
            app_version TEXT,
            notes TEXT
        );

        CREATE TABLE IF NOT EXISTS battery_samples (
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
            derived_percent REAL,
            voltage_mv INTEGER,
            rate_mw INTEGER,
            current_ma_derived REAL,
            est_runtime_sec INTEGER,
            wmi_age_ms INTEGER,
            read_latency_ms INTEGER,
            read_error TEXT,
            raw_json TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_samples_ts ON battery_samples(ts_utc);
        CREATE INDEX IF NOT EXISTS idx_samples_session ON battery_samples(session_id, ts_utc);

        CREATE TABLE IF NOT EXISTS battery_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id INTEGER NOT NULL REFERENCES monitoring_sessions(id),
            sample_id INTEGER REFERENCES battery_samples(id),
            ts_utc TEXT NOT NULL,
            tz_offset_min INTEGER NOT NULL,
            event_type TEXT NOT NULL,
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
        CREATE INDEX IF NOT EXISTS idx_events_ts ON battery_events(ts_utc);
        CREATE INDEX IF NOT EXISTS idx_events_type ON battery_events(event_type);

        CREATE TABLE IF NOT EXISTS battery_anomalies (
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
        CREATE INDEX IF NOT EXISTS idx_anomalies_ts ON battery_anomalies(ts_utc);

        CREATE TABLE IF NOT EXISTS charging_sessions (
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

        CREATE TABLE IF NOT EXISTS discharging_sessions (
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

        CREATE TABLE IF NOT EXISTS monitoring_gaps (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id INTEGER REFERENCES monitoring_sessions(id),
            gap_start_utc TEXT NOT NULL,
            gap_end_utc TEXT NOT NULL,
            duration_s REAL NOT NULL,
            cause TEXT
        );

        CREATE TABLE IF NOT EXISTS application_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ts_utc TEXT NOT NULL,
            level TEXT NOT NULL,
            module TEXT,
            message TEXT NOT NULL,
            exc_text TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_logs_ts ON application_logs(ts_utc);

        CREATE TABLE IF NOT EXISTS application_settings (
            key TEXT PRIMARY KEY,
            value TEXT,
            updated_utc TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS powercfg_capacity_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            imported_utc TEXT NOT NULL,
            start_date TEXT NOT NULL,
            end_date TEXT NOT NULL,
            design_mwh INTEGER,
            full_charge_mwh INTEGER,
            cycle_count INTEGER,
            UNIQUE (start_date, end_date)
        );
        """
    )


MIGRATIONS: list[tuple[int, str, MigrationFn]] = [
    (1, "Initial BatteryWatch schema v1", _migrate_v1),
]


def get_current_version(conn: sqlite3.Connection) -> int:
    """Return the highest applied schema version, or 0 if uninitialized."""
    row = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name='schema_version'"
    ).fetchone()
    if row is None:
        return 0
    ver_row = conn.execute("SELECT COALESCE(MAX(version), 0) FROM schema_version").fetchone()
    return int(ver_row[0]) if ver_row else 0


def apply_migrations(conn: sqlite3.Connection) -> int:
    """Apply all pending migrations in ascending version order."""
    current = get_current_version(conn)
    for version, description, fn in MIGRATIONS:
        if version > current:
            fn(conn)
            ts_utc, _ = utc_now_iso()
            conn.execute(
                "INSERT OR IGNORE INTO schema_version (version, applied_utc, description) VALUES (?, ?, ?)",
                (version, ts_utc, description),
            )
            conn.commit()
            current = version
    return current
