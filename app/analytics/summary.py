"""Analytics and summary calculations with strict NULL honesty."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from app.core.enums import EventType


def _parse_iso(ts_utc: str) -> datetime:
    if ts_utc.endswith("Z"):
        ts_utc = ts_utc[:-1] + "+00:00"
    return datetime.fromisoformat(ts_utc)


@dataclass(slots=True)
class DashboardSummary:
    """Summary card metrics; any uncomputable metric is None (displayed as 'Not available')."""

    total_monitoring_duration_s: float | None
    total_samples: int
    total_decreases: int | None
    total_increases: int | None
    total_anomalies: int
    fastest_observed_decrease_pts: int | None
    average_discharge_rate_pct_per_hr: float | None
    total_charging_sessions: int
    total_discharging_sessions: int
    highest_percent: int | None
    lowest_percent: int | None
    battery_health_pct: float | None


def compute_battery_health_pct(
    full_charge_mwh: int | None,
    design_mwh: int | None,
) -> float | None:
    """Return full_charge / design * 100 only if both positive values exist."""
    if full_charge_mwh is None or design_mwh is None or full_charge_mwh <= 0 or design_mwh <= 0:
        return None
    return round((full_charge_mwh / design_mwh) * 100.0, 2)


def compute_dashboard_summary(
    samples: list[dict[str, Any]],
    events: list[dict[str, Any]],
    anomalies: list[dict[str, Any]],
    charging_sessions: list[dict[str, Any]],
    discharging_sessions: list[dict[str, Any]],
    sessions: list[dict[str, Any]] | None = None,
) -> DashboardSummary:
    """Compute summary statistics strictly from observed records without inventing values."""
    total_samples = len(samples)

    # Monitoring duration from session bounds (or sample span if sessions not provided)
    total_duration_s: float | None = None
    if sessions:
        dur = 0.0
        has_span = False
        for s in sessions:
            start_s = s.get("start_utc")
            end_s = s.get("end_utc")
            if start_s and end_s:
                try:
                    dur += max(0.0, (_parse_iso(end_s) - _parse_iso(start_s)).total_seconds())
                    has_span = True
                except Exception:
                    pass
        if has_span:
            total_duration_s = round(dur, 1)
    if total_duration_s is None and total_samples >= 2:
        try:
            dur = max(0.0, (_parse_iso(samples[-1]["ts_utc"]) - _parse_iso(samples[0]["ts_utc"])).total_seconds())
            total_duration_s = round(dur, 1)
        except Exception:
            total_duration_s = None

    valid_percents = [int(s["percent"]) for s in samples if s.get("percent") is not None]
    highest_pct = max(valid_percents) if valid_percents else None
    lowest_pct = min(valid_percents) if valid_percents else None

    health_pct: float | None = None
    for s in reversed(samples):
        health_pct = compute_battery_health_pct(s.get("full_charge_mwh"), s.get("design_mwh"))
        if health_pct is not None:
            break

    decreases = sum(
        1
        for e in events
        if e.get("event_type") in (EventType.NORMAL_DECREASE.value, EventType.ABNORMAL_DECREASE.value)
    )
    increases = sum(
        1
        for e in events
        if e.get("event_type") in (EventType.INCREASE.value, EventType.ABNORMAL_INCREASE.value)
    )

    drop_vals = [
        int(a["drop_points"])
        for a in anomalies
        if a.get("drop_points") is not None
        and int(a["drop_points"]) > 0
        and a.get("classification") != EventType.ABNORMAL_INCREASE.value
    ]
    if not drop_vals and decreases > 0:
        # Normal decreases are 1 point each when no anomalies occurred.
        fastest_decrease: int | None = 1
    elif drop_vals:
        fastest_decrease = max(drop_vals)
    else:
        fastest_decrease = None

    # Weighted average observed discharge rate across completed discharging sessions
    total_dis_dur_s = 0.0
    total_dis_drop = 0.0
    for ds in discharging_sessions:
        dur = ds.get("duration_s")
        sp = ds.get("start_percent")
        ep = ds.get("end_percent")
        if dur is not None and dur > 0 and sp is not None and ep is not None:
            total_dis_dur_s += float(dur)
            total_dis_drop += max(0.0, float(sp - ep))

    avg_discharge_rate: float | None = None
    if total_dis_dur_s > 0:
        avg_discharge_rate = round((total_dis_drop / total_dis_dur_s) * 3600.0, 2)

    return DashboardSummary(
        total_monitoring_duration_s=total_duration_s,
        total_samples=total_samples,
        total_decreases=decreases if total_samples > 0 else None,
        total_increases=increases if total_samples > 0 else None,
        total_anomalies=len(anomalies),
        fastest_observed_decrease_pts=fastest_decrease,
        average_discharge_rate_pct_per_hr=avg_discharge_rate,
        total_charging_sessions=len(charging_sessions),
        total_discharging_sessions=len(discharging_sessions),
        highest_percent=highest_pct,
        lowest_percent=lowest_pct,
        battery_health_pct=health_pct,
    )
