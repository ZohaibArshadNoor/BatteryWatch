"""Shared immutable and mutable data models for BatteryWatch."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any


def format_utc_iso(dt: datetime) -> str:
    """Format a datetime as UTC ISO 8601 text with millisecond precision."""
    utc_dt = dt.astimezone(timezone.utc)
    return utc_dt.strftime("%Y-%m-%dT%H:%M:%S.") + f"{utc_dt.microsecond // 1000:03d}Z"


def utc_now_iso() -> tuple[str, int]:
    """Return (utc_iso_ms, local_tz_offset_min) for the current instant."""
    local_now = datetime.now().astimezone()
    offset = local_now.utcoffset()
    offset_min = int(offset.total_seconds() // 60) if offset is not None else 0
    return format_utc_iso(local_now), offset_min


def compute_derived_percent(remaining_mwh: int | None, full_charge_mwh: int | None) -> float | None:
    """Return derived percentage (remaining / full_charge * 100) or None if unavailable."""
    if remaining_mwh is None or full_charge_mwh is None or full_charge_mwh <= 0:
        return None
    return round((remaining_mwh / full_charge_mwh) * 100.0, 4)


def compute_derived_current_ma(rate_mw: int | None, voltage_mv: int | None) -> float | None:
    """Return derived current in mA (rate_mw / voltage_mv * 1000) or None if unavailable."""
    if rate_mw is None or voltage_mv is None or voltage_mv <= 0:
        return None
    return round((rate_mw / voltage_mv) * 1000.0, 2)


@dataclass(slots=True)
class BatteryStaticInfo:
    """Static battery metadata reported by Windows/driver."""

    device_name: str | None = None
    manufacturer: str | None = None
    serial_number: str | None = None
    unique_id: str | None = None
    chemistry: str | None = None
    design_mwh: int | None = None
    full_charge_mwh: int | None = None
    cycle_count: int | None = None
    manufacture_date: str | None = None
    source: str | None = None


@dataclass(slots=True)
class BatteryReading:
    """Single point-in-time battery telemetry reading."""

    ts_utc: str
    tz_offset_min: int
    mono_ms: int
    percent: int | None = None
    percent_source: str | None = None
    ac_online: bool | None = None
    charging: bool | None = None
    discharging: bool | None = None
    remaining_mwh: int | None = None
    full_charge_mwh: int | None = None
    design_mwh: int | None = None
    derived_percent: float | None = None
    voltage_mv: int | None = None
    rate_mw: int | None = None
    current_ma_derived: float | None = None
    est_runtime_sec: int | None = None
    wmi_age_ms: int | None = None
    read_latency_ms: int | None = None
    read_error: str | None = None
    raw_json: str | None = None

    @property
    def is_valid_percent(self) -> bool:
        """Return True if a usable percentage value was read."""
        return self.percent is not None and 0 <= self.percent <= 100


@dataclass(slots=True)
class BatteryEvent:
    """A discrete battery state change, anomaly, or lifecycle event."""

    ts_utc: str
    tz_offset_min: int
    event_type: str
    prev_percent: int | None = None
    curr_percent: int | None = None
    change: int | None = None
    charging: bool | None = None
    ac_online: bool | None = None
    elapsed_s: float | None = None
    after_gap: bool = False
    detail_json: str | None = None
    sample_id: int | None = None
    session_id: int | None = None
    id: int | None = None


@dataclass(slots=True)
class BatteryAnomaly:
    """Detailed record for every strict >= 2 percentage point drop."""

    ts_utc: str
    prev_ts_utc: str | None
    prev_percent: int
    curr_percent: int
    drop_points: int
    classification: str
    capacity_evidence: str
    charging: bool | None = None
    ac_online: bool | None = None
    elapsed_s: float | None = None
    after_gap: bool = False
    prev_remaining_mwh: int | None = None
    curr_remaining_mwh: int | None = None
    prev_full_charge_mwh: int | None = None
    curr_full_charge_mwh: int | None = None
    voltage_mv: int | None = None
    rate_mw: int | None = None
    context_json: str | None = None
    event_id: int | None = None
    session_id: int | None = None
    id: int | None = None


@dataclass(slots=True)
class MonitoringGap:
    """Recorded interval when monitoring was interrupted or absent."""

    gap_start_utc: str
    gap_end_utc: str
    duration_s: float
    cause: str
    session_id: int | None = None
    id: int | None = None


@dataclass(slots=True)
class PowerCfgCapacityRecord:
    """Single historical capacity entry parsed from powercfg /batteryreport."""

    start_date: str
    end_date: str
    design_mwh: int | None = None
    full_charge_mwh: int | None = None
    cycle_count: int | None = None


@dataclass(slots=True)
class PowerCfgReport:
    """Summary imported from powercfg /batteryreport /xml at session start."""

    imported_utc: str
    static_info: BatteryStaticInfo | None = None
    history: list[PowerCfgCapacityRecord] = field(default_factory=list)
    recent_usage_count: int = 0
    error: str | None = None
    raw_summary: dict[str, Any] = field(default_factory=dict)
