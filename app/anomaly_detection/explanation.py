"""Pure, evidence-based human-readable explanations for recorded battery anomalies."""

from __future__ import annotations

from dataclasses import dataclass
import json
from typing import Any

from app.core.enums import CapacityEvidence, EventType, NOT_AVAILABLE_TEXT


@dataclass(slots=True)
class AnomalyExplanation:
    """Structured explanation for a single battery_anomalies record."""

    anomaly_id: int | None
    event_id: int | None
    trigger_rule: str
    power_state_text: str
    capacity_detail: str
    continuity_detail: str
    explanation_text: str


def _parse_context(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                return parsed
        except Exception:
            pass
    return {}


def _format_power_state(charging: Any, ac_online: Any) -> str:
    if charging is True or charging == 1:
        return "Charging (AC Online)" if (ac_online is True or ac_online == 1 or ac_online is None) else "Charging"
    if ac_online is True or ac_online == 1:
        return "On AC (Not Charging)"
    if ac_online is False or ac_online == 0:
        return "On Battery (Discharging)"
    return NOT_AVAILABLE_TEXT


def explain_anomaly(row: dict[str, Any]) -> AnomalyExplanation:
    """Build a neutral, evidence-based explanation for a battery anomaly row."""
    anomaly_id = row.get("id")
    event_id = row.get("event_id")
    prev_pct = row.get("prev_percent")
    curr_pct = row.get("curr_percent")
    drop_points = row.get("drop_points")
    if drop_points is None and prev_pct is not None and curr_pct is not None:
        drop_points = int(prev_pct) - int(curr_pct)

    charging = row.get("charging")
    ac_online = row.get("ac_online")
    is_charging = charging is True or charging == 1
    classification = str(row.get("classification") or "")
    ctx = _parse_context(row.get("context_json"))
    reason = str(ctx.get("anomaly_reason") or "")

    power_state = _format_power_state(charging, ac_online)
    elapsed_s = row.get("elapsed_s")
    elapsed_str = f"{float(elapsed_s):.1f}s" if elapsed_s is not None else NOT_AVAILABLE_TEXT

    # 1. Determine the exact rule that triggered this anomaly
    is_increase = (
        classification == EventType.ABNORMAL_INCREASE.value
        or reason in ("increase_gt_1_pct", "increase_gt_1_pct_while_charging")
        or (prev_pct is not None and curr_pct is not None and int(curr_pct) > int(prev_pct))
    )
    pts = abs(int(curr_pct) - int(prev_pct)) if (prev_pct is not None and curr_pct is not None) else abs(int(drop_points or 0))
    if is_increase:
        if is_charging or reason == "increase_gt_1_pct_while_charging":
            trigger_rule = f"Increase > 1% while charging (+{pts}%)"
            cause_sentence = (
                f"Battery jumped upward from {prev_pct}% to {curr_pct}% (+{pts} percentage points) "
                f"over {elapsed_str} while actively charging (exceeds normal 1% step)."
            )
        else:
            trigger_rule = f"Increase > 1% (+{pts}%)"
            cause_sentence = (
                f"Battery jumped upward from {prev_pct}% to {curr_pct}% (+{pts} percentage points) "
                f"over {elapsed_str} while {power_state.lower()} (exceeds normal 1% step)."
            )
    elif classification == "decrease_while_charging" or reason == "decrease_while_charging" or (pts == 1 and is_charging):
        trigger_rule = "Decrease while charging (-1%)"
        cause_sentence = (
            f"Battery dropped from {prev_pct}% to {curr_pct}% (-{pts} percentage point) "
            f"over {elapsed_str} while the laptop was actively charging."
        )
    elif pts >= 2 and (is_charging or reason == "drop_ge_2_points_while_charging"):
        trigger_rule = f"Drop > 1% while charging (-{pts}%)"
        cause_sentence = (
            f"Battery dropped from {prev_pct}% to {curr_pct}% (-{pts} percentage points) "
            f"over {elapsed_str} while actively charging (exceeds 1% limit and occurred on charge)."
        )
    elif pts >= 2 or classification == EventType.ABNORMAL_DECREASE.value:
        trigger_rule = f"Drop > 1% (-{pts}%)"
        cause_sentence = (
            f"Battery dropped from {prev_pct}% to {curr_pct}% (-{pts} percentage points) "
            f"over {elapsed_str} while {power_state.lower()} (exceeds normal 1% step)."
        )
    else:
        trigger_rule = classification or "Battery anomaly"
        cause_sentence = (
            f"Battery changed from {prev_pct}% to {curr_pct}% over {elapsed_str} ({power_state})."
        )

    # 2. Capacity evidence detail (strictly neutral, never diagnoses unproven root cause)
    evidence = str(row.get("capacity_evidence") or CapacityEvidence.UNAVAILABLE.value)
    prev_rem = row.get("prev_remaining_mwh")
    curr_rem = row.get("curr_remaining_mwh")
    rem_span = (
        f"{prev_rem} -> {curr_rem} mWh"
        if (prev_rem is not None and curr_rem is not None)
        else NOT_AVAILABLE_TEXT
    )
    direction_word = "rose" if is_increase else "dropped"
    if evidence == CapacityEvidence.DID_NOT_MOVE.value:
        capacity_detail = (
            f"Raw remaining capacity barely changed ({rem_span}) while displayed percentage {direction_word}."
        )
    elif evidence == CapacityEvidence.MOVED_WITH_PERCENT.value:
        capacity_detail = (
            f"Raw remaining capacity moved alongside the displayed percentage ({rem_span})."
        )
    else:
        capacity_detail = "Raw capacity comparison was unavailable for this interval."

    # 3. Continuity / gap detail
    after_gap = bool(row.get("after_gap"))
    gap_dur = ctx.get("gap_duration_s")
    if after_gap:
        gap_span = f" ({float(gap_dur):.1f}s)" if gap_dur is not None else ""
        continuity_detail = (
            f"Occurred after a monitoring gap{gap_span} (previous reading was before sleep, restart, or interruption)."
        )
    else:
        continuity_detail = f"Observed during continuous polling ({elapsed_str} since previous reading)."

    id_prefix = f"Anomaly #{anomaly_id}" if anomaly_id is not None else "Anomaly"
    if event_id is not None:
        id_prefix = f"{id_prefix} (Event #{event_id})"

    explanation_text = f"{id_prefix}: {cause_sentence} {capacity_detail} {continuity_detail}"

    return AnomalyExplanation(
        anomaly_id=anomaly_id,
        event_id=event_id,
        trigger_rule=trigger_rule,
        power_state_text=power_state,
        capacity_detail=capacity_detail,
        continuity_detail=continuity_detail,
        explanation_text=explanation_text,
    )
