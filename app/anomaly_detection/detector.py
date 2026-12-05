"""Pure battery event and anomaly detection engine (zero GUI, DB, or OS dependencies)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
import json
from typing import Any

from app.core.enums import CapacityEvidence, EventType
from app.core.models import (
    BatteryAnomaly,
    BatteryEvent,
    BatteryReading,
    compute_derived_percent,
)


def _parse_iso(ts_utc: str) -> datetime:
    if ts_utc.endswith("Z"):
        ts_utc = ts_utc[:-1] + "+00:00"
    return datetime.fromisoformat(ts_utc)


def _elapsed_seconds(prev: BatteryReading, curr: BatteryReading) -> float:
    if curr.mono_ms >= prev.mono_ms and prev.mono_ms > 0:
        return round((curr.mono_ms - prev.mono_ms) / 1000.0, 3)
    try:
        return round(max(0.0, (_parse_iso(curr.ts_utc) - _parse_iso(prev.ts_utc)).total_seconds()), 3)
    except Exception:
        return 0.0


def classify_capacity_evidence(prev: BatteryReading, curr: BatteryReading, delta_pct: int) -> str:
    """Return a neutral descriptive label comparing derived capacity change with percentage change."""
    prev_derived = prev.derived_percent
    if prev_derived is None:
        prev_derived = compute_derived_percent(prev.remaining_mwh, prev.full_charge_mwh)
    curr_derived = curr.derived_percent
    if curr_derived is None:
        curr_derived = compute_derived_percent(curr.remaining_mwh, curr.full_charge_mwh)

    if prev_derived is None or curr_derived is None:
        return CapacityEvidence.UNAVAILABLE.value

    if delta_pct <= 0:
        derived_delta = prev_derived - curr_derived
        magnitude = abs(delta_pct)
    else:
        derived_delta = curr_derived - prev_derived
        magnitude = delta_pct

    # Consider capacity as having moved with percent if derived % moved at least half the reported change (min 1.0 pt).
    threshold = max(0.5 * magnitude, 1.0)
    if derived_delta >= threshold:
        return CapacityEvidence.MOVED_WITH_PERCENT.value
    return CapacityEvidence.DID_NOT_MOVE.value


@dataclass(slots=True)
class DetectionResult:
    """Events and optional anomaly produced by processing one reading."""

    events: list[BatteryEvent] = field(default_factory=list)
    anomaly: BatteryAnomaly | None = None
    skipped_invalid: bool = False


class BatteryEventDetector:
    """Stateful, pure-logic detector for battery percentage, power-state, and capacity events."""

    def __init__(
        self,
        fcc_change_threshold_pct: float = 2.0,
        remaining_change_threshold_pct: float = 3.0,
    ) -> None:
        self._fcc_change_threshold_pct = float(fcc_change_threshold_pct)
        self._remaining_change_threshold_pct = float(remaining_change_threshold_pct)
        self._prev_valid: BatteryReading | None = None

    @property
    def previous_reading(self) -> BatteryReading | None:
        return self._prev_valid

    def reset(self) -> None:
        self._prev_valid = None

    def seed_previous(self, reading: BatteryReading) -> None:
        """Seed the detector with the last valid reading from before a restart."""
        if reading.is_valid_percent:
            self._prev_valid = reading

    def process(
        self,
        reading: BatteryReading,
        after_gap: bool = False,
        gap_duration_s: float | None = None,
    ) -> DetectionResult:
        """Compare reading against the previous valid reading and return detected events."""
        if not reading.is_valid_percent:
            return DetectionResult(skipped_invalid=True)

        prev = self._prev_valid
        self._prev_valid = reading
        if prev is None:
            return DetectionResult()

        elapsed_s = _elapsed_seconds(prev, reading)
        events: list[BatteryEvent] = []
        anomaly: BatteryAnomaly | None = None

        assert prev.percent is not None and reading.percent is not None
        delta_pct = reading.percent - prev.percent

        base_context: dict[str, Any] = {
            "prev_ts_utc": prev.ts_utc,
            "curr_ts_utc": reading.ts_utc,
            "elapsed_s": elapsed_s,
            "after_gap": after_gap,
            "gap_duration_s": gap_duration_s,
            "prev_charging": prev.charging,
            "curr_charging": reading.charging,
            "prev_ac_online": prev.ac_online,
            "curr_ac_online": reading.ac_online,
            "prev_remaining_mwh": prev.remaining_mwh,
            "curr_remaining_mwh": reading.remaining_mwh,
            "prev_full_charge_mwh": prev.full_charge_mwh,
            "curr_full_charge_mwh": reading.full_charge_mwh,
            "prev_derived_percent": prev.derived_percent,
            "curr_derived_percent": reading.derived_percent,
            "voltage_mv": reading.voltage_mv,
            "rate_mw": reading.rate_mw,
        }

        # 1. Percentage change rules:
        #    - Any drop >= 2 percentage points in any power state is an anomaly.
        #    - Any decrease (even 1 point) while actively charging is also an anomaly.
        #    - Any increase >= 2 percentage points (> 1%) in any power state is also an anomaly.
        is_charging_decrease = delta_pct < 0 and reading.charging is True
        if delta_pct <= -2 or is_charging_decrease:
            drop_points = -delta_pct
            evidence = classify_capacity_evidence(prev, reading, delta_pct)
            classification = (
                EventType.ABNORMAL_DECREASE.value
                if drop_points >= 2
                else "decrease_while_charging"
            )
            anom_ctx = dict(base_context)
            anom_ctx["capacity_evidence"] = evidence
            anom_ctx["drop_points"] = drop_points
            anom_ctx["anomaly_reason"] = (
                "drop_ge_2_points_while_charging"
                if (drop_points >= 2 and reading.charging is True)
                else ("drop_ge_2_points" if drop_points >= 2 else "decrease_while_charging")
            )

            ev = BatteryEvent(
                ts_utc=reading.ts_utc,
                tz_offset_min=reading.tz_offset_min,
                event_type=EventType.ABNORMAL_DECREASE.value,
                prev_percent=prev.percent,
                curr_percent=reading.percent,
                change=delta_pct,
                charging=reading.charging,
                ac_online=reading.ac_online,
                elapsed_s=elapsed_s,
                after_gap=after_gap,
                detail_json=json.dumps(anom_ctx, separators=(",", ":")),
            )
            events.append(ev)
            anomaly = BatteryAnomaly(
                ts_utc=reading.ts_utc,
                prev_ts_utc=prev.ts_utc,
                prev_percent=prev.percent,
                curr_percent=reading.percent,
                drop_points=drop_points,
                classification=classification,
                capacity_evidence=evidence,
                charging=reading.charging,
                ac_online=reading.ac_online,
                elapsed_s=elapsed_s,
                after_gap=after_gap,
                prev_remaining_mwh=prev.remaining_mwh,
                curr_remaining_mwh=reading.remaining_mwh,
                prev_full_charge_mwh=prev.full_charge_mwh,
                curr_full_charge_mwh=reading.full_charge_mwh,
                voltage_mv=reading.voltage_mv,
                rate_mw=reading.rate_mw,
                context_json=json.dumps(anom_ctx, separators=(",", ":")),
            )
        elif delta_pct == -1:
            events.append(
                BatteryEvent(
                    ts_utc=reading.ts_utc,
                    tz_offset_min=reading.tz_offset_min,
                    event_type=EventType.NORMAL_DECREASE.value,
                    prev_percent=prev.percent,
                    curr_percent=reading.percent,
                    change=-1,
                    charging=reading.charging,
                    ac_online=reading.ac_online,
                    elapsed_s=elapsed_s,
                    after_gap=after_gap,
                    detail_json=json.dumps(base_context, separators=(",", ":")),
                )
            )
        elif delta_pct >= 2:
            evidence = classify_capacity_evidence(prev, reading, delta_pct)
            anom_ctx = dict(base_context)
            anom_ctx["capacity_evidence"] = evidence
            anom_ctx["increase_points"] = delta_pct
            anom_ctx["anomaly_reason"] = (
                "increase_gt_1_pct_while_charging"
                if reading.charging is True
                else "increase_gt_1_pct"
            )

            ev = BatteryEvent(
                ts_utc=reading.ts_utc,
                tz_offset_min=reading.tz_offset_min,
                event_type=EventType.ABNORMAL_INCREASE.value,
                prev_percent=prev.percent,
                curr_percent=reading.percent,
                change=delta_pct,
                charging=reading.charging,
                ac_online=reading.ac_online,
                elapsed_s=elapsed_s,
                after_gap=after_gap,
                detail_json=json.dumps(anom_ctx, separators=(",", ":")),
            )
            events.append(ev)
            anomaly = BatteryAnomaly(
                ts_utc=reading.ts_utc,
                prev_ts_utc=prev.ts_utc,
                prev_percent=prev.percent,
                curr_percent=reading.percent,
                drop_points=-delta_pct,
                classification=EventType.ABNORMAL_INCREASE.value,
                capacity_evidence=evidence,
                charging=reading.charging,
                ac_online=reading.ac_online,
                elapsed_s=elapsed_s,
                after_gap=after_gap,
                prev_remaining_mwh=prev.remaining_mwh,
                curr_remaining_mwh=reading.remaining_mwh,
                prev_full_charge_mwh=prev.full_charge_mwh,
                curr_full_charge_mwh=reading.full_charge_mwh,
                voltage_mv=reading.voltage_mv,
                rate_mw=reading.rate_mw,
                context_json=json.dumps(anom_ctx, separators=(",", ":")),
            )
        elif delta_pct == 1:
            events.append(
                BatteryEvent(
                    ts_utc=reading.ts_utc,
                    tz_offset_min=reading.tz_offset_min,
                    event_type=EventType.INCREASE.value,
                    prev_percent=prev.percent,
                    curr_percent=reading.percent,
                    change=delta_pct,
                    charging=reading.charging,
                    ac_online=reading.ac_online,
                    elapsed_s=elapsed_s,
                    after_gap=after_gap,
                    detail_json=json.dumps(base_context, separators=(",", ":")),
                )
            )

        # 2. Charging state change
        if prev.charging is not None and reading.charging is not None and prev.charging != reading.charging:
            events.append(
                BatteryEvent(
                    ts_utc=reading.ts_utc,
                    tz_offset_min=reading.tz_offset_min,
                    event_type=EventType.CHARGING_CHANGE.value,
                    prev_percent=prev.percent,
                    curr_percent=reading.percent,
                    change=delta_pct,
                    charging=reading.charging,
                    ac_online=reading.ac_online,
                    elapsed_s=elapsed_s,
                    after_gap=after_gap,
                    detail_json=json.dumps(
                        {
                            **base_context,
                            "transition": "started_charging" if reading.charging else "stopped_charging",
                        },
                        separators=(",", ":"),
                    ),
                )
            )

        # 3. AC connection change
        if prev.ac_online is not None and reading.ac_online is not None and prev.ac_online != reading.ac_online:
            events.append(
                BatteryEvent(
                    ts_utc=reading.ts_utc,
                    tz_offset_min=reading.tz_offset_min,
                    event_type=EventType.AC_CHANGE.value,
                    prev_percent=prev.percent,
                    curr_percent=reading.percent,
                    change=delta_pct,
                    charging=reading.charging,
                    ac_online=reading.ac_online,
                    elapsed_s=elapsed_s,
                    after_gap=after_gap,
                    detail_json=json.dumps(
                        {
                            **base_context,
                            "transition": "ac_connected" if reading.ac_online else "ac_disconnected",
                        },
                        separators=(",", ":"),
                    ),
                )
            )

        # 4. Capacity heuristics (separate from strict anomaly rule)
        capacity_reasons: list[dict[str, Any]] = []
        if (
            prev.full_charge_mwh is not None
            and reading.full_charge_mwh is not None
            and prev.full_charge_mwh > 0
        ):
            fcc_diff_pct = abs(reading.full_charge_mwh - prev.full_charge_mwh) / prev.full_charge_mwh * 100.0
            if fcc_diff_pct > self._fcc_change_threshold_pct:
                capacity_reasons.append({
                    "kind": "full_charge_capacity_shift",
                    "prev_mwh": prev.full_charge_mwh,
                    "curr_mwh": reading.full_charge_mwh,
                    "change_pct": round(fcc_diff_pct, 3),
                    "threshold_pct": self._fcc_change_threshold_pct,
                })

        ref_fcc = reading.full_charge_mwh or prev.full_charge_mwh
        if (
            not after_gap
            and prev.remaining_mwh is not None
            and reading.remaining_mwh is not None
            and ref_fcc is not None
            and ref_fcc > 0
        ):
            rem_diff_pct = abs(reading.remaining_mwh - prev.remaining_mwh) / ref_fcc * 100.0
            if rem_diff_pct > self._remaining_change_threshold_pct:
                capacity_reasons.append({
                    "kind": "remaining_capacity_jump",
                    "prev_mwh": prev.remaining_mwh,
                    "curr_mwh": reading.remaining_mwh,
                    "ref_full_charge_mwh": ref_fcc,
                    "change_pct_of_fcc": round(rem_diff_pct, 3),
                    "threshold_pct": self._remaining_change_threshold_pct,
                })

        if capacity_reasons:
            events.append(
                BatteryEvent(
                    ts_utc=reading.ts_utc,
                    tz_offset_min=reading.tz_offset_min,
                    event_type=EventType.CAPACITY_CHANGE.value,
                    prev_percent=prev.percent,
                    curr_percent=reading.percent,
                    change=delta_pct,
                    charging=reading.charging,
                    ac_online=reading.ac_online,
                    elapsed_s=elapsed_s,
                    after_gap=after_gap,
                    detail_json=json.dumps(
                        {**base_context, "heuristic_triggers": capacity_reasons},
                        separators=(",", ":"),
                    ),
                )
            )

        return DetectionResult(events=events, anomaly=anomaly)
