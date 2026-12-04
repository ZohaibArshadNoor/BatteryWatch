"""UTF-8 CSV exporter for BatteryWatch tables."""

from __future__ import annotations

import csv
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

from app.database.queries import BatteryQueryRepository


def format_iso_with_offset(ts_utc: str | None, tz_offset_min: int | None = None) -> str:
    """Convert UTC ISO string into ISO 8601 string with explicit UTC offset."""
    if not ts_utc:
        return ""
    try:
        iso = ts_utc[:-1] + "+00:00" if ts_utc.endswith("Z") else ts_utc
        dt = datetime.fromisoformat(iso)
        if tz_offset_min is not None:
            tz = timezone(timedelta(minutes=int(tz_offset_min)))
            dt = dt.astimezone(tz)
        return dt.isoformat(timespec="milliseconds")
    except Exception:
        return str(ts_utc)


def _csv_cell(val: Any) -> str:
    if val is None:
        return ""
    return str(val)


def export_csv_bundle(
    db_path: Path,
    output_dir: Path,
    start_utc: str | None = None,
    end_utc: str | None = None,
    prefix: str = "batterywatch",
    on_progress: Callable[[int, str], None] | None = None,
) -> dict[str, Path]:
    """Export one UTF-8 CSV per table for the selected UTC range.

    NULL values are written as empty fields (''). Timestamps include explicit
    ISO 8601 offsets.
    """
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    repo = BatteryQueryRepository(db_path)

    samples = repo.get_samples(start_utc=start_utc, end_utc=end_utc)
    events = repo.get_events(start_utc=start_utc, end_utc=end_utc)
    anomalies = repo.get_anomalies(start_utc=start_utc, end_utc=end_utc)
    charging = repo.get_charging_sessions(start_utc=start_utc, end_utc=end_utc)
    discharging = repo.get_discharging_sessions(start_utc=start_utc, end_utc=end_utc)
    gaps = repo.get_gaps(start_utc=start_utc, end_utc=end_utc)

    created: dict[str, Path] = {}

    def _write_table(
        table_name: str,
        headers: list[str],
        rows: list[list[Any]],
        pct: int,
    ) -> None:
        out_path = output_dir / f"{prefix}_{table_name}.csv"
        with open(out_path, "w", encoding="utf-8", newline="") as fh:
            writer = csv.writer(fh)
            writer.writerow(headers)
            for row in rows:
                writer.writerow([_csv_cell(c) for c in row])
        created[table_name] = out_path
        if on_progress is not None:
            on_progress(pct, f"Exported {table_name}.csv")

    _write_table(
        "battery_samples",
        [
            "id", "session_id", "ts_local_iso", "ts_utc", "tz_offset_min", "mono_ms",
            "percent", "percent_source", "ac_online", "charging", "discharging",
            "remaining_mwh", "full_charge_mwh", "design_mwh", "derived_percent",
            "voltage_mv", "rate_mw", "current_ma_derived", "est_runtime_sec",
            "wmi_age_ms", "read_latency_ms", "read_error",
        ],
        [
            [
                r.get("id"),
                r.get("session_id"),
                format_iso_with_offset(r.get("ts_utc"), r.get("tz_offset_min")),
                format_iso_with_offset(r.get("ts_utc"), 0),
                r.get("tz_offset_min"),
                r.get("mono_ms"),
                r.get("percent"),
                r.get("percent_source"),
                r.get("ac_online"),
                r.get("charging"),
                r.get("discharging"),
                r.get("remaining_mwh"),
                r.get("full_charge_mwh"),
                r.get("design_mwh"),
                r.get("derived_percent"),
                r.get("voltage_mv"),
                r.get("rate_mw"),
                r.get("current_ma_derived"),
                r.get("est_runtime_sec"),
                r.get("wmi_age_ms"),
                r.get("read_latency_ms"),
                r.get("read_error"),
            ]
            for r in samples
        ],
        20,
    )

    _write_table(
        "battery_events",
        [
            "id", "session_id", "sample_id", "ts_local_iso", "ts_utc", "tz_offset_min",
            "event_type", "prev_percent", "curr_percent", "change",
            "charging", "ac_online", "elapsed_s", "after_gap", "capacity_evidence", "detail_json",
        ],
        [
            [
                r.get("id"),
                r.get("session_id"),
                r.get("sample_id"),
                format_iso_with_offset(r.get("ts_utc"), r.get("tz_offset_min")),
                format_iso_with_offset(r.get("ts_utc"), 0),
                r.get("tz_offset_min"),
                r.get("event_type"),
                r.get("prev_percent"),
                r.get("curr_percent"),
                r.get("change"),
                r.get("charging"),
                r.get("ac_online"),
                r.get("elapsed_s"),
                r.get("after_gap"),
                r.get("capacity_evidence"),
                r.get("detail_json"),
            ]
            for r in events
        ],
        40,
    )

    _write_table(
        "battery_anomalies",
        [
            "id", "event_id", "session_id", "ts_utc", "prev_ts_utc",
            "prev_percent", "curr_percent", "drop_points", "classification",
            "capacity_evidence", "charging", "ac_online", "elapsed_s", "after_gap",
            "prev_remaining_mwh", "curr_remaining_mwh", "prev_full_charge_mwh",
            "curr_full_charge_mwh", "voltage_mv", "rate_mw", "context_json",
        ],
        [
            [
                r.get("id"),
                r.get("event_id"),
                r.get("session_id"),
                format_iso_with_offset(r.get("ts_utc"), 0),
                format_iso_with_offset(r.get("prev_ts_utc"), 0),
                r.get("prev_percent"),
                r.get("curr_percent"),
                r.get("drop_points"),
                r.get("classification"),
                r.get("capacity_evidence"),
                r.get("charging"),
                r.get("ac_online"),
                r.get("elapsed_s"),
                r.get("after_gap"),
                r.get("prev_remaining_mwh"),
                r.get("curr_remaining_mwh"),
                r.get("prev_full_charge_mwh"),
                r.get("curr_full_charge_mwh"),
                r.get("voltage_mv"),
                r.get("rate_mw"),
                r.get("context_json"),
            ]
            for r in anomalies
        ],
        60,
    )

    _write_table(
        "charging_sessions",
        ["id", "monitoring_session_id", "start_utc", "end_utc", "start_percent", "end_percent", "duration_s", "ac_info", "end_reason"],
        [
            [
                r.get("id"),
                r.get("monitoring_session_id"),
                format_iso_with_offset(r.get("start_utc"), 0),
                format_iso_with_offset(r.get("end_utc"), 0),
                r.get("start_percent"),
                r.get("end_percent"),
                r.get("duration_s"),
                r.get("ac_info"),
                r.get("end_reason"),
            ]
            for r in charging
        ],
        75,
    )

    _write_table(
        "discharging_sessions",
        [
            "id", "monitoring_session_id", "start_utc", "end_utc",
            "start_percent", "end_percent", "duration_s", "observed_rate_pct_per_hour", "end_reason",
        ],
        [
            [
                r.get("id"),
                r.get("monitoring_session_id"),
                format_iso_with_offset(r.get("start_utc"), 0),
                format_iso_with_offset(r.get("end_utc"), 0),
                r.get("start_percent"),
                r.get("end_percent"),
                r.get("duration_s"),
                r.get("observed_rate_pct_per_hour"),
                r.get("end_reason"),
            ]
            for r in discharging
        ],
        90,
    )

    _write_table(
        "monitoring_gaps",
        ["id", "session_id", "gap_start_utc", "gap_end_utc", "duration_s", "cause"],
        [
            [
                r.get("id"),
                r.get("session_id"),
                format_iso_with_offset(r.get("gap_start_utc"), 0),
                format_iso_with_offset(r.get("gap_end_utc"), 0),
                r.get("duration_s"),
                r.get("cause"),
            ]
            for r in gaps
        ],
        100,
    )

    return created
