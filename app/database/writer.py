"""Dedicated single-writer SQLite thread with buffered sample flushes, immediate events, and DB recovery."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from datetime import datetime, timezone
import queue
import sqlite3
import threading
import time
from typing import Any, Callable

from app.core.enums import APP_VERSION, GapCause, SessionEndReason
from app.core.models import (
    BatteryAnomaly,
    BatteryEvent,
    BatteryReading,
    MonitoringGap,
    PowerCfgReport,
    format_utc_iso,
    utc_now_iso,
)
from app.database.connection import (
    DatabaseStartupResult,
    create_backup,
    initialize_database_with_recovery,
    open_write_connection,
)


def _bool_int(val: bool | None) -> int | None:
    if val is None:
        return None
    return 1 if val else 0


def _parse_iso(ts_utc: str) -> datetime:
    if ts_utc.endswith("Z"):
        ts_utc = ts_utc[:-1] + "+00:00"
    return datetime.fromisoformat(ts_utc)


@dataclass(slots=True)
class _WriteOp:
    kind: str
    payload: Any
    event: threading.Event | None = None
    result: Any = None
    error: BaseException | None = None


class DatabaseWriter:
    """Owns the sole SQLite write connection and processes all writes on one thread."""

    def __init__(
        self,
        db_path,
        backups_dir,
        flush_interval_s: float = 5.0,
        max_backups: int = 10,
        max_buffer_samples: int = 5000,
        backup_interval_s: float = 6 * 3600.0,
        on_log: Callable[[str, str, str], None] | None = None,
    ) -> None:
        self._db_path = db_path
        self._backups_dir = backups_dir
        self._flush_interval_s = max(0.5, float(flush_interval_s))
        self._max_backups = max_backups
        self._max_buffer_samples = max(1, int(max_buffer_samples))
        self._backup_interval_s = max(60.0, float(backup_interval_s))
        self._on_log = on_log

        self._queue: queue.Queue[_WriteOp] = queue.Queue()
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._conn: sqlite3.Connection | None = None

        self._sample_buffer: deque[tuple[int, BatteryReading]] = deque()
        self._last_flush_mono = time.monotonic()
        self._last_backup_mono = time.monotonic()
        self._startup_result: DatabaseStartupResult | None = None
        self._dropped_sample_count = 0
        self._db_unavailable = False

    @property
    def startup_result(self) -> DatabaseStartupResult | None:
        return self._startup_result

    @property
    def dropped_sample_count(self) -> int:
        return self._dropped_sample_count

    def _emit_log(self, level: str, message: str) -> None:
        if self._on_log is not None:
            self._on_log(level, "database", message)

    def start(self) -> DatabaseStartupResult:
        """Initialize/verify DB, start writer thread, and return startup diagnostics."""
        if self._thread is not None and self._thread.is_alive():
            assert self._startup_result is not None
            return self._startup_result

        self._startup_result = initialize_database_with_recovery(
            self._db_path,
            self._backups_dir,
            max_backups=self._max_backups,
        )
        self._conn = open_write_connection(self._db_path)
        self._stop_event.clear()
        self._last_flush_mono = time.monotonic()
        self._last_backup_mono = time.monotonic()
        self._thread = threading.Thread(
            target=self._run_loop,
            name="BatteryWatchDBWriter",
            daemon=True,
        )
        self._thread.start()
        return self._startup_result

    def _submit_sync(self, kind: str, payload: Any, timeout_s: float = 10.0) -> Any:
        done = threading.Event()
        op = _WriteOp(kind=kind, payload=payload, event=done)
        self._queue.put(op)
        if not done.wait(timeout=timeout_s):
            raise TimeoutError(f"Database operation {kind} timed out")
        if op.error is not None:
            raise op.error
        return op.result

    def _submit_async(self, kind: str, payload: Any) -> None:
        self._queue.put(_WriteOp(kind=kind, payload=payload))

    def start_monitoring_session(
        self,
        start_utc: str | None = None,
        tz_offset_min: int | None = None,
        app_version: str = APP_VERSION,
        notes: str | None = None,
    ) -> tuple[int, MonitoringGap | None]:
        """Close any dangling previous session as crash_detected + start a new session."""
        if start_utc is None or tz_offset_min is None:
            now_utc, now_tz = utc_now_iso()
            start_utc = start_utc or now_utc
            tz_offset_min = now_tz if tz_offset_min is None else tz_offset_min
        return self._submit_sync(
            "start_session",
            {
                "start_utc": start_utc,
                "tz_offset_min": tz_offset_min,
                "app_version": app_version,
                "notes": notes,
            },
        )

    def end_monitoring_session(
        self,
        session_id: int,
        end_reason: str = SessionEndReason.CLEAN_EXIT.value,
        end_utc: str | None = None,
    ) -> None:
        """Flush buffered samples and close an active monitoring session."""
        if end_utc is None:
            end_utc, _ = utc_now_iso()
        self._submit_sync(
            "end_session",
            {"session_id": session_id, "end_reason": end_reason, "end_utc": end_utc},
        )

    def enqueue_sample(self, session_id: int, reading: BatteryReading) -> None:
        """Queue a raw 1-second sample (buffered up to flush_interval_s)."""
        self._submit_async("sample", (session_id, reading))

    def flush(self) -> None:
        """Synchronously flush all buffered samples to SQLite."""
        self._submit_sync("flush", None)

    def write_event_and_anomaly(
        self,
        session_id: int,
        reading: BatteryReading | None,
        event: BatteryEvent,
        anomaly: BatteryAnomaly | None = None,
    ) -> int:
        """Flush sample if provided, then commit event (and optional anomaly) immediately."""
        return self._submit_sync(
            "event_and_anomaly",
            {
                "session_id": session_id,
                "reading": reading,
                "event": event,
                "anomaly": anomaly,
            },
        )

    def write_gap(self, session_id: int | None, gap: MonitoringGap) -> int:
        """Commit a monitoring gap immediately."""
        return self._submit_sync("gap", (session_id, gap))

    def write_powercfg_report(self, report: PowerCfgReport) -> None:
        """Persist imported powercfg daily capacity history rows."""
        self._submit_async("powercfg", report)

    def upsert_setting(self, key: str, value: str | None) -> None:
        """Persist an application setting value."""
        self._submit_sync("setting", (key, value))

    def write_log(self, level: str, module: str, message: str, exc_text: str | None = None) -> None:
        """Queue an application log entry for SQLite persistence."""
        ts_utc, _ = utc_now_iso()
        self._submit_async("log", (ts_utc, level, module, message, exc_text))

    def open_charging_session(
        self,
        monitoring_session_id: int,
        start_utc: str,
        start_percent: int | None,
        ac_info: str | None = None,
    ) -> int:
        return self._submit_sync(
            "open_charging_session",
            (monitoring_session_id, start_utc, start_percent, ac_info),
        )

    def close_charging_session(
        self,
        charge_session_id: int,
        end_utc: str,
        end_percent: int | None,
        duration_s: float,
        end_reason: str,
    ) -> None:
        self._submit_sync(
            "close_charging_session",
            (charge_session_id, end_utc, end_percent, duration_s, end_reason),
        )

    def open_discharging_session(
        self,
        monitoring_session_id: int,
        start_utc: str,
        start_percent: int | None,
    ) -> int:
        return self._submit_sync(
            "open_discharging_session",
            (monitoring_session_id, start_utc, start_percent),
        )

    def close_discharging_session(
        self,
        discharge_session_id: int,
        end_utc: str,
        end_percent: int | None,
        duration_s: float,
        observed_rate_pct_per_hour: float | None,
        end_reason: str,
    ) -> None:
        self._submit_sync(
            "close_discharging_session",
            (discharge_session_id, end_utc, end_percent, duration_s, observed_rate_pct_per_hour, end_reason),
        )

    def create_manual_backup(self) -> str | None:
        """Create a consistent SQLite backup on the writer thread and return path string."""
        path = self._submit_sync("backup", None, timeout_s=30.0)
        return str(path) if path is not None else None

    def stop(self, timeout_s: float = 10.0) -> None:
        """Flush pending writes and stop the writer thread cleanly."""
        if self._thread is None:
            return
        try:
            self.flush()
        except Exception:
            pass
        self._stop_event.set()
        self._submit_async("stop", None)
        self._thread.join(timeout=timeout_s)
        self._thread = None
        if self._conn is not None:
            try:
                self._conn.close()
            except Exception:
                pass
            self._conn = None

    # ------------------------------------------------------------------
    # Writer thread internals
    # ------------------------------------------------------------------
    def _ensure_conn(self) -> sqlite3.Connection:
        if self._conn is None:
            self._conn = open_write_connection(self._db_path)
        return self._conn

    def _insert_sample(self, conn: sqlite3.Connection, session_id: int, r: BatteryReading) -> int:
        cur = conn.execute(
            """
            INSERT INTO battery_samples (
                session_id, ts_utc, tz_offset_min, mono_ms,
                percent, percent_source, ac_online, charging, discharging,
                remaining_mwh, full_charge_mwh, design_mwh, derived_percent,
                voltage_mv, rate_mw, current_ma_derived, est_runtime_sec,
                wmi_age_ms, read_latency_ms, read_error, raw_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                session_id,
                r.ts_utc,
                r.tz_offset_min,
                r.mono_ms,
                r.percent,
                r.percent_source,
                _bool_int(r.ac_online),
                _bool_int(r.charging),
                _bool_int(r.discharging),
                r.remaining_mwh,
                r.full_charge_mwh,
                r.design_mwh,
                r.derived_percent,
                r.voltage_mv,
                r.rate_mw,
                r.current_ma_derived,
                r.est_runtime_sec,
                r.wmi_age_ms,
                r.read_latency_ms,
                r.read_error,
                r.raw_json,
            ),
        )
        return int(cur.lastrowid)

    def _flush_sample_buffer(self) -> None:
        if not self._sample_buffer:
            return
        conn = self._ensure_conn()
        batch = list(self._sample_buffer)
        try:
            for session_id, reading in batch:
                self._insert_sample(conn, session_id, reading)
            conn.commit()
            self._sample_buffer.clear()
            self._last_flush_mono = time.monotonic()
            if self._db_unavailable:
                self._db_unavailable = False
                self._emit_log("INFO", "SQLite connection recovered; buffered samples flushed")
        except sqlite3.Error as exc:
            try:
                conn.rollback()
            except sqlite3.Error:
                pass
            self._db_unavailable = True
            self._emit_log("ERROR", f"SQLite sample flush failed (keeping {len(self._sample_buffer)} buffered): {exc}")
            raise

    def _buffer_sample(self, session_id: int, reading: BatteryReading) -> None:
        if len(self._sample_buffer) >= self._max_buffer_samples:
            self._sample_buffer.popleft()
            self._dropped_sample_count += 1
            if self._dropped_sample_count == 1 or self._dropped_sample_count % 100 == 0:
                self._emit_log(
                    "ERROR",
                    f"Write buffer limit ({self._max_buffer_samples}) reached; dropped {self._dropped_sample_count} oldest sample(s)",
                )
        self._sample_buffer.append((session_id, reading))

    def _handle_op(self, op: _WriteOp) -> bool:
        """Process one write operation. Return False to stop loop."""
        if op.kind == "stop":
            try:
                self._flush_sample_buffer()
            except sqlite3.Error:
                pass
            return False

        if op.kind == "sample":
            session_id, reading = op.payload
            self._buffer_sample(session_id, reading)
            return True

        conn = self._ensure_conn()

        if op.kind == "flush":
            self._flush_sample_buffer()
            return True

        if op.kind == "start_session":
            start_utc = op.payload["start_utc"]
            tz_offset_min = op.payload["tz_offset_min"]
            app_version = op.payload["app_version"]
            notes = op.payload["notes"]

            # Detect any unclosed previous monitoring session.
            crash_gap: MonitoringGap | None = None
            open_rows = conn.execute(
                "SELECT id, start_utc FROM monitoring_sessions WHERE end_utc IS NULL ORDER BY id DESC"
            ).fetchall()
            for row in open_rows:
                prev_id = int(row["id"])
                last_sample = conn.execute(
                    "SELECT ts_utc FROM battery_samples WHERE session_id = ? ORDER BY id DESC LIMIT 1",
                    (prev_id,),
                ).fetchone()
                end_ts = str(last_sample["ts_utc"]) if last_sample else str(row["start_utc"])
                conn.execute(
                    "UPDATE monitoring_sessions SET end_utc = ?, end_reason = ? WHERE id = ?",
                    (end_ts, SessionEndReason.CRASH_DETECTED.value, prev_id),
                )
                try:
                    duration_s = max(0.0, (_parse_iso(start_utc) - _parse_iso(end_ts)).total_seconds())
                except Exception:
                    duration_s = 0.0
                if crash_gap is None:
                    cur_gap = conn.execute(
                        """
                        INSERT INTO monitoring_gaps (session_id, gap_start_utc, gap_end_utc, duration_s, cause)
                        VALUES (?, ?, ?, ?, ?)
                        """,
                        (prev_id, end_ts, start_utc, round(duration_s, 3), GapCause.CRASH.value),
                    )
                    crash_gap = MonitoringGap(
                        id=int(cur_gap.lastrowid),
                        session_id=prev_id,
                        gap_start_utc=end_ts,
                        gap_end_utc=start_utc,
                        duration_s=round(duration_s, 3),
                        cause=GapCause.CRASH.value,
                    )

            cur = conn.execute(
                """
                INSERT INTO monitoring_sessions (start_utc, tz_offset_min, app_version, notes)
                VALUES (?, ?, ?, ?)
                """,
                (start_utc, tz_offset_min, app_version, notes),
            )
            new_session_id = int(cur.lastrowid)
            conn.commit()
            op.result = (new_session_id, crash_gap)
            return True

        if op.kind == "end_session":
            self._flush_sample_buffer()
            conn.execute(
                "UPDATE monitoring_sessions SET end_utc = ?, end_reason = ? WHERE id = ?",
                (op.payload["end_utc"], op.payload["end_reason"], op.payload["session_id"]),
            )
            conn.commit()
            return True

        if op.kind == "event_and_anomaly":
            session_id = op.payload["session_id"]
            reading: BatteryReading | None = op.payload["reading"]
            event: BatteryEvent = op.payload["event"]
            anomaly: BatteryAnomaly | None = op.payload["anomaly"]

            if reading is not None:
                self._buffer_sample(session_id, reading)
            self._flush_sample_buffer()

            sample_id = event.sample_id
            if sample_id is None and reading is not None:
                row = conn.execute(
                    "SELECT id FROM battery_samples WHERE session_id = ? ORDER BY id DESC LIMIT 1",
                    (session_id,),
                ).fetchone()
                if row is not None:
                    sample_id = int(row["id"])

            cur = conn.execute(
                """
                INSERT OR IGNORE INTO battery_events (
                    session_id, sample_id, ts_utc, tz_offset_min, event_type,
                    prev_percent, curr_percent, change, charging, ac_online,
                    elapsed_s, after_gap, detail_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    session_id,
                    sample_id,
                    event.ts_utc,
                    event.tz_offset_min,
                    event.event_type,
                    event.prev_percent,
                    event.curr_percent,
                    event.change,
                    _bool_int(event.charging),
                    _bool_int(event.ac_online),
                    event.elapsed_s,
                    1 if event.after_gap else 0,
                    event.detail_json,
                ),
            )
            if cur.rowcount == 0:
                existing = conn.execute(
                    """
                    SELECT id FROM battery_events
                    WHERE session_id = ? AND sample_id IS ? AND event_type = ?
                    """,
                    (session_id, sample_id, event.event_type),
                ).fetchone()
                event_id = int(existing["id"]) if existing else 0
            else:
                event_id = int(cur.lastrowid)

            if anomaly is not None and event_id > 0:
                conn.execute(
                    """
                    INSERT OR IGNORE INTO battery_anomalies (
                        event_id, session_id, ts_utc, prev_ts_utc,
                        prev_percent, curr_percent, drop_points, classification,
                        capacity_evidence, charging, ac_online, elapsed_s, after_gap,
                        prev_remaining_mwh, curr_remaining_mwh,
                        prev_full_charge_mwh, curr_full_charge_mwh,
                        voltage_mv, rate_mw, context_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        event_id,
                        session_id,
                        anomaly.ts_utc,
                        anomaly.prev_ts_utc,
                        anomaly.prev_percent,
                        anomaly.curr_percent,
                        anomaly.drop_points,
                        anomaly.classification,
                        anomaly.capacity_evidence,
                        _bool_int(anomaly.charging),
                        _bool_int(anomaly.ac_online),
                        anomaly.elapsed_s,
                        1 if anomaly.after_gap else 0,
                        anomaly.prev_remaining_mwh,
                        anomaly.curr_remaining_mwh,
                        anomaly.prev_full_charge_mwh,
                        anomaly.curr_full_charge_mwh,
                        anomaly.voltage_mv,
                        anomaly.rate_mw,
                        anomaly.context_json,
                    ),
                )
            conn.commit()
            op.result = event_id
            return True

        if op.kind == "gap":
            session_id, gap = op.payload
            cur = conn.execute(
                """
                INSERT INTO monitoring_gaps (session_id, gap_start_utc, gap_end_utc, duration_s, cause)
                VALUES (?, ?, ?, ?, ?)
                """,
                (session_id, gap.gap_start_utc, gap.gap_end_utc, gap.duration_s, gap.cause),
            )
            conn.commit()
            op.result = int(cur.lastrowid)
            return True

        if op.kind == "powercfg":
            report: PowerCfgReport = op.payload
            for entry in report.history:
                conn.execute(
                    """
                    INSERT OR IGNORE INTO powercfg_capacity_history (
                        imported_utc, start_date, end_date, design_mwh, full_charge_mwh, cycle_count
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        report.imported_utc,
                        entry.start_date,
                        entry.end_date,
                        entry.design_mwh,
                        entry.full_charge_mwh,
                        entry.cycle_count,
                    ),
                )
            conn.commit()
            return True

        if op.kind == "setting":
            key, value = op.payload
            ts_utc, _ = utc_now_iso()
            conn.execute(
                """
                INSERT INTO application_settings (key, value, updated_utc)
                VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_utc = excluded.updated_utc
                """,
                (key, value, ts_utc),
            )
            conn.commit()
            return True

        if op.kind == "log":
            ts_utc, level, module, message, exc_text = op.payload
            conn.execute(
                """
                INSERT INTO application_logs (ts_utc, level, module, message, exc_text)
                VALUES (?, ?, ?, ?, ?)
                """,
                (ts_utc, level, module, message, exc_text),
            )
            conn.commit()
            return True

        if op.kind == "open_charging_session":
            mon_id, start_utc, start_pct, ac_info = op.payload
            cur = conn.execute(
                """
                INSERT INTO charging_sessions (monitoring_session_id, start_utc, start_percent, ac_info)
                VALUES (?, ?, ?, ?)
                """,
                (mon_id, start_utc, start_pct, ac_info),
            )
            conn.commit()
            op.result = int(cur.lastrowid)
            return True

        if op.kind == "close_charging_session":
            cid, end_utc, end_pct, dur_s, reason = op.payload
            conn.execute(
                """
                UPDATE charging_sessions
                SET end_utc = ?, end_percent = ?, duration_s = ?, end_reason = ?
                WHERE id = ?
                """,
                (end_utc, end_pct, dur_s, reason, cid),
            )
            conn.commit()
            return True

        if op.kind == "open_discharging_session":
            mon_id, start_utc, start_pct = op.payload
            cur = conn.execute(
                """
                INSERT INTO discharging_sessions (monitoring_session_id, start_utc, start_percent)
                VALUES (?, ?, ?)
                """,
                (mon_id, start_utc, start_pct),
            )
            conn.commit()
            op.result = int(cur.lastrowid)
            return True

        if op.kind == "close_discharging_session":
            did, end_utc, end_pct, dur_s, rate_pct_hr, reason = op.payload
            conn.execute(
                """
                UPDATE discharging_sessions
                SET end_utc = ?, end_percent = ?, duration_s = ?,
                    observed_rate_pct_per_hour = ?, end_reason = ?
                WHERE id = ?
                """,
                (end_utc, end_pct, dur_s, rate_pct_hr, reason, did),
            )
            conn.commit()
            return True

        if op.kind == "backup":
            self._flush_sample_buffer()
            op.result = create_backup(self._db_path, self._backups_dir, max_backups=self._max_backups)
            self._last_backup_mono = time.monotonic()
            return True

        raise ValueError(f"Unknown write operation kind: {op.kind}")

    def _run_loop(self) -> None:
        while not self._stop_event.is_set() or not self._queue.empty():
            try:
                op = self._queue.get(timeout=0.5)
            except queue.Empty:
                op = None

            if op is not None:
                keep_running = True
                try:
                    keep_running = self._handle_op(op)
                except BaseException as exc:
                    op.error = exc
                    if isinstance(exc, sqlite3.Error):
                        self._db_unavailable = True
                        self._emit_log("ERROR", f"Database write operation '{op.kind}' failed: {exc}")
                finally:
                    if op.event is not None:
                        op.event.set()
                if not keep_running:
                    break

            now = time.monotonic()
            if self._sample_buffer and (now - self._last_flush_mono) >= self._flush_interval_s:
                try:
                    self._flush_sample_buffer()
                except sqlite3.Error:
                    pass

            if (now - self._last_backup_mono) >= self._backup_interval_s:
                try:
                    create_backup(self._db_path, self._backups_dir, max_backups=self._max_backups)
                    self._last_backup_mono = now
                except Exception as exc:
                    self._emit_log("WARNING", f"Scheduled backup failed: {exc}")
                    self._last_backup_mono = now
