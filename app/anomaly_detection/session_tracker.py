"""Pure charging and discharging session tracker."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from app.core.models import BatteryReading


def _parse_iso(ts_utc: str) -> datetime:
    if ts_utc.endswith("Z"):
        ts_utc = ts_utc[:-1] + "+00:00"
    return datetime.fromisoformat(ts_utc)


def _duration_s(start_utc: str, end_utc: str, start_mono_ms: int, end_mono_ms: int) -> float:
    if end_mono_ms >= start_mono_ms and start_mono_ms > 0:
        return round((end_mono_ms - start_mono_ms) / 1000.0, 3)
    try:
        return round(max(0.0, (_parse_iso(end_utc) - _parse_iso(start_utc)).total_seconds()), 3)
    except Exception:
        return 0.0


@dataclass(slots=True)
class ActiveSessionState:
    """In-memory active charging or discharging session."""

    kind: str  # "charging" or "discharging"
    db_id: int | None
    start_utc: str
    start_mono_ms: int
    start_percent: int | None
    ac_info: str | None = None


@dataclass(slots=True)
class ClosedSessionRecord:
    """Transition record emitted when a charging or discharging session ends."""

    kind: str
    db_id: int | None
    start_utc: str
    end_utc: str
    start_percent: int | None
    end_percent: int | None
    duration_s: float
    observed_rate_pct_per_hour: float | None
    end_reason: str


@dataclass(slots=True)
class OpenedSessionRecord:
    """Transition record emitted when a new charging or discharging session starts."""

    kind: str
    start_utc: str
    start_percent: int | None
    ac_info: str | None = None


class PowerSessionTracker:
    """Tracks charging and discharging sessions cleanly from ordered BatteryReadings."""

    def __init__(self) -> None:
        self._active: ActiveSessionState | None = None
        self._last_valid: BatteryReading | None = None

    @property
    def active_session(self) -> ActiveSessionState | None:
        return self._active

    def set_active_db_id(self, db_id: int) -> None:
        if self._active is not None:
            self._active.db_id = db_id

    @staticmethod
    def _classify_kind(reading: BatteryReading) -> str | None:
        if reading.charging is True:
            return "charging"
        if reading.discharging is True or (reading.ac_online is False and reading.charging is False):
            return "discharging"
        return None

    def process(
        self,
        reading: BatteryReading,
        after_gap: bool = False,
    ) -> tuple[ClosedSessionRecord | None, OpenedSessionRecord | None]:
        """Update session state for a new reading. Returns (closed_session, opened_session)."""
        if not reading.is_valid_percent:
            return None, None

        desired = self._classify_kind(reading)
        closed: ClosedSessionRecord | None = None
        opened: OpenedSessionRecord | None = None

        if self._active is not None and (after_gap or desired != self._active.kind):
            end_ref = self._last_valid if (after_gap and self._last_valid is not None) else reading
            closed = self._close_current(
                end_utc=end_ref.ts_utc,
                end_mono_ms=end_ref.mono_ms,
                end_percent=end_ref.percent,
                end_reason="gap_interrupted" if after_gap else "state_change",
            )

        if self._active is None and desired is not None:
            ac_info = "AC Online" if reading.ac_online else None
            self._active = ActiveSessionState(
                kind=desired,
                db_id=None,
                start_utc=reading.ts_utc,
                start_mono_ms=reading.mono_ms,
                start_percent=reading.percent,
                ac_info=ac_info,
            )
            opened = OpenedSessionRecord(
                kind=desired,
                start_utc=reading.ts_utc,
                start_percent=reading.percent,
                ac_info=ac_info,
            )

        self._last_valid = reading
        return closed, opened

    def force_close(self, end_utc: str, end_mono_ms: int, end_percent: int | None, reason: str) -> ClosedSessionRecord | None:
        """Close any currently active session (e.g. on app shutdown)."""
        if self._active is None:
            return None
        return self._close_current(end_utc, end_mono_ms, end_percent, reason)

    def _close_current(
        self,
        end_utc: str,
        end_mono_ms: int,
        end_percent: int | None,
        end_reason: str,
    ) -> ClosedSessionRecord:
        assert self._active is not None
        act = self._active
        dur_s = _duration_s(act.start_utc, end_utc, act.start_mono_ms, end_mono_ms)

        rate_pct_per_hr: float | None = None
        if (
            act.kind == "discharging"
            and dur_s > 0
            and act.start_percent is not None
            and end_percent is not None
        ):
            drop = act.start_percent - end_percent
            rate_pct_per_hr = round((drop / dur_s) * 3600.0, 2)

        rec = ClosedSessionRecord(
            kind=act.kind,
            db_id=act.db_id,
            start_utc=act.start_utc,
            end_utc=end_utc,
            start_percent=act.start_percent,
            end_percent=end_percent,
            duration_s=dur_s,
            observed_rate_pct_per_hour=rate_pct_per_hr,
            end_reason=end_reason,
        )
        self._active = None
        return rec
