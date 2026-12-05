"""Unit tests for Phase 3 part 1: pure battery event and anomaly detection."""

from __future__ import annotations

from app.anomaly_detection.detector import BatteryEventDetector
from app.core.enums import CapacityEvidence, EventType
from app.core.models import BatteryReading, compute_derived_percent


def _r(
    sec: int,
    pct: int | None,
    *,
    ac: bool | None = False,
    chg: bool | None = False,
    rem: int | None = None,
    fcc: int | None = 70000,
) -> BatteryReading:
    ts = f"2026-12-04T10:00:{sec:02d}.000Z" if sec < 60 else f"2026-12-04T10:{sec // 60:02d}:{sec % 60:02d}.000Z"
    return BatteryReading(
        ts_utc=ts,
        tz_offset_min=0,
        mono_ms=1000 + sec * 1000,
        percent=pct,
        ac_online=ac,
        charging=chg,
        discharging=(not chg and ac is False) if (chg is not None and ac is not None) else None,
        remaining_mwh=rem,
        full_charge_mwh=fcc,
        derived_percent=compute_derived_percent(rem, fcc),
        voltage_mv=12000,
        rate_mw=-15000 if not chg else 30000,
    )


def test_spec_section_12_percentage_sequence() -> None:
    detector = BatteryEventDetector()
    # 100 -> 99 -> 98 -> 97 -> 95 -> 90 -> 91 -> 95 -> 95
    seq = [100, 99, 98, 97, 95, 90, 91, 95, 95]
    observed: list[tuple[int, int, str | None]] = []

    for idx, pct in enumerate(seq):
        res = detector.process(_r(idx, pct, rem=pct * 700))
        if idx == 0:
            assert res.events == []
        elif pct == 95 and seq[idx - 1] == 95:
            assert res.events == []  # unchanged creates no percentage event
        else:
            pct_events = [
                e for e in res.events
                if e.event_type in (
                    EventType.NORMAL_DECREASE.value,
                    EventType.ABNORMAL_DECREASE.value,
                    EventType.INCREASE.value,
                    EventType.ABNORMAL_INCREASE.value,
                )
            ]
            assert len(pct_events) == 1
            observed.append((pct_events[0].prev_percent, pct_events[0].curr_percent, pct_events[0].event_type))

    assert observed == [
        (100, 99, EventType.NORMAL_DECREASE.value),
        (99, 98, EventType.NORMAL_DECREASE.value),
        (98, 97, EventType.NORMAL_DECREASE.value),
        (97, 95, EventType.ABNORMAL_DECREASE.value),
        (95, 90, EventType.ABNORMAL_DECREASE.value),
        (90, 91, EventType.INCREASE.value),
        (91, 95, EventType.ABNORMAL_INCREASE.value),
    ]


def test_consecutive_anomalies_never_suppressed() -> None:
    detector = BatteryEventDetector()
    detector.process(_r(0, 95))
    r1 = detector.process(_r(1, 92))
    r2 = detector.process(_r(2, 88))
    r3 = detector.process(_r(3, 85))
    assert r1.anomaly is not None and r1.anomaly.drop_points == 3
    assert r2.anomaly is not None and r2.anomaly.drop_points == 4
    assert r3.anomaly is not None and r3.anomaly.drop_points == 3


def test_anomaly_in_charging_and_ac_not_charging_states() -> None:
    detector = BatteryEventDetector()
    detector.process(_r(0, 80, ac=True, chg=True))
    res_chg = detector.process(_r(1, 77, ac=True, chg=True))
    assert res_chg.anomaly is not None and res_chg.anomaly.charging is True
    assert res_chg.anomaly.classification == EventType.ABNORMAL_DECREASE.value

    # Even a 1-point decrease while actively charging must be flagged as an anomaly
    res_chg_1pt = detector.process(_r(2, 76, ac=True, chg=True))
    assert res_chg_1pt.anomaly is not None
    assert res_chg_1pt.anomaly.charging is True
    assert res_chg_1pt.anomaly.drop_points == 1
    assert res_chg_1pt.anomaly.classification == "decrease_while_charging"
    assert any(e.event_type == EventType.ABNORMAL_DECREASE.value for e in res_chg_1pt.events)

    # A 1-point decrease on AC when NOT charging remains a normal decrease
    res_ac_1pt = detector.process(_r(3, 75, ac=True, chg=False))
    assert res_ac_1pt.anomaly is None
    assert any(e.event_type == EventType.NORMAL_DECREASE.value for e in res_ac_1pt.events)

    # A 2+ point drop on AC when NOT charging is still an anomaly
    res_ac_idle = detector.process(_r(4, 73, ac=True, chg=False))
    assert res_ac_idle.anomaly is not None
    assert res_ac_idle.anomaly.ac_online is True
    assert res_ac_idle.anomaly.charging is False


def test_ac_and_charging_state_change_events() -> None:
    detector = BatteryEventDetector()
    detector.process(_r(0, 60, ac=False, chg=False))
    res1 = detector.process(_r(1, 60, ac=True, chg=True))
    types1 = {e.event_type for e in res1.events}
    assert types1 == {EventType.AC_CHANGE.value, EventType.CHARGING_CHANGE.value}

    res2 = detector.process(_r(2, 60, ac=False, chg=False))
    types2 = {e.event_type for e in res2.events}
    assert types2 == {EventType.AC_CHANGE.value, EventType.CHARGING_CHANGE.value}


def test_capacity_evidence_labels_and_after_gap_tag() -> None:
    detector = BatteryEventDetector()
    # 1. Capacity did not move (remaining stayed ~90%) while displayed % dropped 90 -> 85
    detector.process(_r(0, 90, rem=63000, fcc=70000))
    res_flat = detector.process(_r(10, 85, rem=62900, fcc=70000), after_gap=True, gap_duration_s=10.0)
    assert res_flat.anomaly is not None
    assert res_flat.anomaly.after_gap is True
    assert res_flat.anomaly.elapsed_s == 10.0
    assert res_flat.anomaly.capacity_evidence == CapacityEvidence.DID_NOT_MOVE.value

    # 2. Capacity moved with percent (85% -> 80% in both derived and displayed)
    res_moved = detector.process(_r(11, 80, rem=56000, fcc=70000))
    assert res_moved.anomaly is not None
    assert res_moved.anomaly.capacity_evidence == CapacityEvidence.MOVED_WITH_PERCENT.value

    # 3. Capacity unavailable (NULL remaining_mwh)
    res_unavail = detector.process(_r(12, 75, rem=None, fcc=70000))
    assert res_unavail.anomaly is not None
    assert res_unavail.anomaly.capacity_evidence == CapacityEvidence.UNAVAILABLE.value


def test_capacity_change_heuristics_and_invalid_reading_skip() -> None:
    detector = BatteryEventDetector(fcc_change_threshold_pct=2.0, remaining_change_threshold_pct=3.0)
    detector.process(_r(0, 80, rem=56000, fcc=70000))

    # Invalid reading (failed read) must be skipped and not emit events or overwrite prev
    bad = _r(1, None)
    bad.read_error = "read failed"
    res_bad = detector.process(bad)
    assert res_bad.skipped_invalid is True
    assert res_bad.events == []

    # FCC jumped > 2% (70000 -> 65000 = 7.14%) and remaining jumped > 3% (56000 -> 50000)
    res_cap = detector.process(_r(2, 80, rem=50000, fcc=65000))
    assert any(e.event_type == EventType.CAPACITY_CHANGE.value for e in res_cap.events)


def test_abnormal_increase_gt_1_pct_while_charging_and_discharging() -> None:
    detector = BatteryEventDetector()
    detector.process(_r(0, 50, ac=True, chg=True, rem=35000, fcc=70000))

    # +1% while charging is a normal increase
    res_norm = detector.process(_r(1, 51, ac=True, chg=True, rem=35700, fcc=70000))
    assert res_norm.anomaly is None
    assert any(e.event_type == EventType.INCREASE.value for e in res_norm.events)

    # +3% while charging (> 1% increase) must be flagged as an anomaly
    res_chg_jump = detector.process(_r(2, 54, ac=True, chg=True, rem=35800, fcc=70000))
    assert res_chg_jump.anomaly is not None
    assert res_chg_jump.anomaly.classification == EventType.ABNORMAL_INCREASE.value
    assert res_chg_jump.anomaly.capacity_evidence == CapacityEvidence.DID_NOT_MOVE.value
    assert any(e.event_type == EventType.ABNORMAL_INCREASE.value for e in res_chg_jump.events)

    # +4% while on battery (> 1% increase) is also an anomaly
    res_bat_jump = detector.process(_r(3, 58, ac=False, chg=False, rem=40600, fcc=70000))
    assert res_bat_jump.anomaly is not None
    assert res_bat_jump.anomaly.classification == EventType.ABNORMAL_INCREASE.value
    assert res_bat_jump.anomaly.capacity_evidence == CapacityEvidence.MOVED_WITH_PERCENT.value
