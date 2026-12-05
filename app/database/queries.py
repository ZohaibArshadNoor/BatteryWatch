"""Read-only SQLite query repository for UI, analytics, and exports."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from app.database.connection import open_readonly_connection


class BatteryQueryRepository:
    """Executes read-only queries against BatteryWatch SQLite database."""

    def __init__(self, db_path: Path) -> None:
        self._db_path = Path(db_path)

    def _fetchall(self, sql: str, params: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
        if not self._db_path.exists():
            return []
        conn = open_readonly_connection(self._db_path)
        try:
            rows = conn.execute(sql, params).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()

    def _fetchone(self, sql: str, params: tuple[Any, ...] = ()) -> dict[str, Any] | None:
        if not self._db_path.exists():
            return None
        conn = open_readonly_connection(self._db_path)
        try:
            row = conn.execute(sql, params).fetchone()
            return dict(row) if row is not None else None
        finally:
            conn.close()

    def get_sessions(self) -> list[dict[str, Any]]:
        return self._fetchall("SELECT * FROM monitoring_sessions ORDER BY id ASC")

    def get_samples(
        self,
        start_utc: str | None = None,
        end_utc: str | None = None,
        limit: int | None = None,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if start_utc is not None:
            clauses.append("ts_utc >= ?")
            params.append(start_utc)
        if end_utc is not None:
            clauses.append("ts_utc <= ?")
            params.append(end_utc)
        where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        limit_sql = f" LIMIT {int(limit)}" if limit is not None else ""
        return self._fetchall(
            f"SELECT * FROM battery_samples {where} ORDER BY ts_utc ASC, id ASC{limit_sql}",
            tuple(params),
        )

    def get_recent_samples(self, limit: int = 3600) -> list[dict[str, Any]]:
        rows = self._fetchall(
            "SELECT * FROM battery_samples ORDER BY ts_utc DESC, id DESC LIMIT ?",
            (int(limit),),
        )
        rows.reverse()
        return rows

    def get_latest_sample(self) -> dict[str, Any] | None:
        return self._fetchone("SELECT * FROM battery_samples ORDER BY id DESC LIMIT 1")

    def get_latest_valid_sample(self) -> dict[str, Any] | None:
        return self._fetchone(
            "SELECT * FROM battery_samples WHERE percent IS NOT NULL ORDER BY id DESC LIMIT 1"
        )

    def get_previous_closed_session(self, current_session_id: int) -> dict[str, Any] | None:
        return self._fetchone(
            "SELECT * FROM monitoring_sessions WHERE id < ? ORDER BY id DESC LIMIT 1",
            (int(current_session_id),),
        )

    def get_events(
        self,
        start_utc: str | None = None,
        end_utc: str | None = None,
        event_type: str | None = None,
        after_gap: bool | None = None,
        search_text: str | None = None,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if start_utc is not None:
            clauses.append("e.ts_utc >= ?")
            params.append(start_utc)
        if end_utc is not None:
            clauses.append("e.ts_utc <= ?")
            params.append(end_utc)
        if event_type is not None:
            clauses.append("e.event_type = ?")
            params.append(event_type)
        if after_gap is not None:
            clauses.append("e.after_gap = ?")
            params.append(1 if after_gap else 0)
        if search_text:
            clauses.append(
                "(e.event_type LIKE ? OR COALESCE(e.detail_json, '') LIKE ? OR COALESCE(a.capacity_evidence, '') LIKE ?)"
            )
            like = f"%{search_text}%"
            params.extend([like, like, like])
        where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        return self._fetchall(
            f"""
            SELECT e.*, a.id AS anomaly_id, a.drop_points, a.classification, a.capacity_evidence
            FROM battery_events e
            LEFT JOIN battery_anomalies a ON a.event_id = e.id
            {where}
            ORDER BY e.ts_utc ASC, e.id ASC
            """,
            tuple(params),
        )

    def get_anomalies(
        self,
        start_utc: str | None = None,
        end_utc: str | None = None,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if start_utc is not None:
            clauses.append("ts_utc >= ?")
            params.append(start_utc)
        if end_utc is not None:
            clauses.append("ts_utc <= ?")
            params.append(end_utc)
        where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        return self._fetchall(
            f"SELECT * FROM battery_anomalies {where} ORDER BY ts_utc ASC, id ASC",
            tuple(params),
        )

    def get_charging_sessions(
        self,
        start_utc: str | None = None,
        end_utc: str | None = None,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if start_utc is not None:
            clauses.append("start_utc >= ?")
            params.append(start_utc)
        if end_utc is not None:
            clauses.append("start_utc <= ?")
            params.append(end_utc)
        where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        return self._fetchall(
            f"SELECT * FROM charging_sessions {where} ORDER BY start_utc ASC, id ASC",
            tuple(params),
        )

    def get_discharging_sessions(
        self,
        start_utc: str | None = None,
        end_utc: str | None = None,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if start_utc is not None:
            clauses.append("start_utc >= ?")
            params.append(start_utc)
        if end_utc is not None:
            clauses.append("start_utc <= ?")
            params.append(end_utc)
        where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        return self._fetchall(
            f"SELECT * FROM discharging_sessions {where} ORDER BY start_utc ASC, id ASC",
            tuple(params),
        )

    def get_gaps(
        self,
        start_utc: str | None = None,
        end_utc: str | None = None,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if start_utc is not None:
            clauses.append("gap_end_utc >= ?")
            params.append(start_utc)
        if end_utc is not None:
            clauses.append("gap_start_utc <= ?")
            params.append(end_utc)
        where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        return self._fetchall(
            f"SELECT * FROM monitoring_gaps {where} ORDER BY gap_start_utc ASC, id ASC",
            tuple(params),
        )

    def get_logs(self, limit: int = 200) -> list[dict[str, Any]]:
        return self._fetchall(
            "SELECT * FROM application_logs ORDER BY id DESC LIMIT ?",
            (int(limit),),
        )

    def get_setting(self, key: str, default: str | None = None) -> str | None:
        row = self._fetchone("SELECT value FROM application_settings WHERE key = ?", (key,))
        if row is None:
            return default
        return row["value"]

    def get_powercfg_history(self) -> list[dict[str, Any]]:
        return self._fetchall(
            "SELECT * FROM powercfg_capacity_history ORDER BY start_date ASC"
        )
