"""Windows desktop anomaly notifications (always saved to DB first, failures logged)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import logging
from typing import Callable

from app.core.models import BatteryAnomaly


def format_anomaly_notification(anomaly: BatteryAnomaly, tz_offset_min: int = 0) -> tuple[str, str]:
    """Build exact title and body per Section 8 specification."""
    try:
        iso = anomaly.ts_utc[:-1] + "+00:00" if anomaly.ts_utc.endswith("Z") else anomaly.ts_utc
        dt = datetime.fromisoformat(iso).astimezone(timezone(timedelta(minutes=int(tz_offset_min))))
        time_str = dt.strftime("%H:%M:%S")
    except Exception:
        time_str = anomaly.ts_utc

    title = "BATTERY ANOMALY DETECTED"
    if anomaly.curr_percent > anomaly.prev_percent:
        inc = anomaly.curr_percent - anomaly.prev_percent
        change_line = f"Increase: +{inc} percentage points"
    else:
        change_line = f"Drop: {anomaly.drop_points} percentage points"
    body = (
        f"Previous reading: {anomaly.prev_percent}%\n"
        f"Current reading: {anomaly.curr_percent}%\n"
        f"{change_line}\n"
        f"Time: {time_str}"
    )
    return title, body


class AnomalyNotifier:
    """Dispatches anomaly notifications while logging attempts and isolating failures."""

    def __init__(
        self,
        send_fn: Callable[[str, str], None] | None = None,
        logger: logging.Logger | None = None,
    ) -> None:
        self._send_fn = send_fn
        self._logger = logger or logging.getLogger("batterywatch.notifications")

    def set_sender(self, send_fn: Callable[[str, str], None] | None) -> None:
        self._send_fn = send_fn

    def notify_anomaly(self, anomaly: BatteryAnomaly, tz_offset_min: int = 0) -> bool:
        """Attempt to show a desktop notification; never raises on failure."""
        title, body = format_anomaly_notification(anomaly, tz_offset_min=tz_offset_min)
        if self._send_fn is None:
            self._logger.warning(
                "Notification skipped (no active tray sender) for anomaly %s%% -> %s%%",
                anomaly.prev_percent,
                anomaly.curr_percent,
            )
            return False

        try:
            self._send_fn(title, body)
            self._logger.info(
                "Notification sent for anomaly %s%% -> %s%% (-%s pts)",
                anomaly.prev_percent,
                anomaly.curr_percent,
                anomaly.drop_points,
            )
            return True
        except Exception as exc:
            self._logger.error(
                "Notification failed for anomaly %s%% -> %s%%: %s",
                anomaly.prev_percent,
                anomaly.curr_percent,
                exc,
                exc_info=True,
            )
            return False

    def notify_info(self, title: str, message: str) -> bool:
        """Send an informational tray message safely."""
        if self._send_fn is None:
            return False
        try:
            self._send_fn(title, message)
            self._logger.info("Info notification sent: %s", title)
            return True
        except Exception as exc:
            self._logger.error("Info notification failed (%s): %s", title, exc)
            return False
