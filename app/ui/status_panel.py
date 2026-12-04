"""Main live battery status panel showing honest reported, derived, and estimated metrics."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from PySide6 import QtWidgets

from app.analytics.summary import compute_battery_health_pct
from app.core.enums import MonitoringState, NOT_AVAILABLE_TEXT


def format_local_ts(ts_utc: str | None, tz_offset_min: int | None) -> str:
    """Convert UTC ISO timestamp + offset minutes to readable local timestamp."""
    if not ts_utc:
        return NOT_AVAILABLE_TEXT
    try:
        iso = ts_utc[:-1] + "+00:00" if ts_utc.endswith("Z") else ts_utc
        dt = datetime.fromisoformat(iso)
        if tz_offset_min is not None:
            dt = dt.astimezone(timezone(timedelta(minutes=int(tz_offset_min))))
        return dt.strftime("%Y-%m-%d %H:%M:%S")
    except Exception:
        return ts_utc


def format_duration(seconds: int | float | None) -> str:
    """Format seconds as Xh Ym Zs or 'Not available'."""
    if seconds is None:
        return NOT_AVAILABLE_TEXT
    sec = max(0, int(round(seconds)))
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    if h > 0:
        return f"{h}h {m:02d}m {s:02d}s"
    if m > 0:
        return f"{m}m {s:02d}s"
    return f"{s}s"


class _StatusCard(QtWidgets.QFrame):
    def __init__(self, title: str, parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("CardFrame")
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(12, 10, 12, 10)
        lay.setSpacing(3)
        self.title_lbl = QtWidgets.QLabel(title)
        self.title_lbl.setObjectName("CardTitle")
        self.value_lbl = QtWidgets.QLabel(NOT_AVAILABLE_TEXT)
        self.value_lbl.setObjectName("CardValue")
        self.sub_lbl = QtWidgets.QLabel("")
        self.sub_lbl.setObjectName("CardSub")
        self.sub_lbl.setWordWrap(True)
        lay.addWidget(self.title_lbl)
        lay.addWidget(self.value_lbl)
        lay.addWidget(self.sub_lbl)

    def set_value(self, value: str, sub: str = "") -> None:
        self.value_lbl.setText(value)
        self.sub_lbl.setText(sub)
        self.sub_lbl.setVisible(bool(sub))


class StatusPanel(QtWidgets.QWidget):
    """Displays live battery telemetry and monitoring engine status."""

    def __init__(self, parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)
        grid = QtWidgets.QGridLayout(self)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(8)

        self.percent_card = _StatusCard("Current Percentage (Reported)")
        self.power_state_card = _StatusCard("Charge / Discharge State")
        self.ac_card = _StatusCard("AC Power Status")
        self.health_card = _StatusCard("Battery Health (Derived)")
        self.voltage_card = _StatusCard("Voltage (Reported)")
        self.capacity_card = _StatusCard("Capacity (Reported)")
        self.runtime_card = _StatusCard("Remaining Time (Windows Estimate)")
        self.monitor_card = _StatusCard("Monitoring Status")

        cards = [
            self.percent_card,
            self.power_state_card,
            self.ac_card,
            self.health_card,
            self.voltage_card,
            self.capacity_card,
            self.runtime_card,
            self.monitor_card,
        ]
        for idx, card in enumerate(cards):
            grid.addWidget(card, idx // 4, idx % 4)

    def update_status(
        self,
        sample: dict[str, Any] | None,
        monitor_state: MonitoringState,
    ) -> None:
        if sample is None:
            for c in (
                self.percent_card,
                self.power_state_card,
                self.ac_card,
                self.health_card,
                self.voltage_card,
                self.capacity_card,
                self.runtime_card,
            ):
                c.set_value(NOT_AVAILABLE_TEXT)
            self.monitor_card.set_value(monitor_state.value.capitalize(), "Last sample: Not available")
            return

        pct = sample.get("percent")
        derived_pct = sample.get("derived_percent")
        pct_text = f"{pct}%" if pct is not None else NOT_AVAILABLE_TEXT
        derived_sub = (
            f"Derived capacity %: {derived_pct:.2f}%"
            if derived_pct is not None
            else "Derived capacity %: Not available"
        )
        self.percent_card.set_value(pct_text, derived_sub)

        charging = sample.get("charging")
        discharging = sample.get("discharging")
        if charging:
            state_txt = "Charging"
        elif discharging:
            state_txt = "Discharging"
        elif charging is False and discharging is False:
            state_txt = "Idle / Not charging"
        else:
            state_txt = NOT_AVAILABLE_TEXT

        rate_mw = sample.get("rate_mw")
        curr_ma = sample.get("current_ma_derived")
        rate_sub = f"Rate: {rate_mw} mW" if rate_mw is not None else "Rate: Not available"
        if curr_ma is not None:
            rate_sub += f" ({curr_ma:.0f} mA derived)"
        self.power_state_card.set_value(state_txt, rate_sub)

        ac = sample.get("ac_online")
        if ac is None:
            ac_txt = NOT_AVAILABLE_TEXT
        else:
            ac_txt = "Connected" if bool(ac) else "Disconnected"
        self.ac_card.set_value(ac_txt, f"Source: {sample.get('percent_source') or NOT_AVAILABLE_TEXT}")

        fcc = sample.get("full_charge_mwh")
        design = sample.get("design_mwh")
        health = compute_battery_health_pct(fcc, design)
        if health is not None:
            self.health_card.set_value(f"{health:.2f}%", f"{fcc} / {design} mWh")
        else:
            self.health_card.set_value(NOT_AVAILABLE_TEXT, "Requires full-charge & design capacity")

        volt = sample.get("voltage_mv")
        self.voltage_card.set_value(f"{volt} mV" if volt is not None else NOT_AVAILABLE_TEXT)

        rem = sample.get("remaining_mwh")
        if rem is not None or fcc is not None:
            rem_s = f"{rem} mWh" if rem is not None else NOT_AVAILABLE_TEXT
            fcc_s = f"{fcc} mWh" if fcc is not None else NOT_AVAILABLE_TEXT
            self.capacity_card.set_value(rem_s, f"Full charge: {fcc_s}")
        else:
            self.capacity_card.set_value(NOT_AVAILABLE_TEXT)

        est = sample.get("est_runtime_sec")
        self.runtime_card.set_value(
            format_duration(est) if est is not None else NOT_AVAILABLE_TEXT,
            "Estimated by Windows (not guaranteed)",
        )

        last_ts = format_local_ts(sample.get("ts_utc"), sample.get("tz_offset_min"))
        err = sample.get("read_error")
        sub = f"Last sample: {last_ts}"
        if err:
            sub += f" | Error: {err[:60]}"
        self.monitor_card.set_value(monitor_state.value.capitalize(), sub)
