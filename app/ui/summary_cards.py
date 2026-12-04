"""Summary metric cards for BatteryWatch dashboard."""

from __future__ import annotations

from PySide6 import QtWidgets

from app.analytics.summary import DashboardSummary
from app.core.enums import NOT_AVAILABLE_TEXT
from app.ui.status_panel import _StatusCard, format_duration


class SummaryCardsWidget(QtWidgets.QWidget):
    """Displays the 8 summary cards required by Section 7."""

    def __init__(self, parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)
        grid = QtWidgets.QGridLayout(self)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(8)

        self.duration_card = _StatusCard("Total Monitoring Duration")
        self.decreases_card = _StatusCard("Total Decreases")
        self.increases_card = _StatusCard("Total Increases")
        self.anomalies_card = _StatusCard("Number of Anomalies")
        self.fastest_drop_card = _StatusCard("Fastest Observed Decrease")
        self.avg_rate_card = _StatusCard("Avg Observed Discharge Rate")
        self.charging_sessions_card = _StatusCard("Total Charging Sessions")
        self.discharging_sessions_card = _StatusCard("Total Discharging Sessions")

        cards = [
            self.duration_card,
            self.decreases_card,
            self.increases_card,
            self.anomalies_card,
            self.fastest_drop_card,
            self.avg_rate_card,
            self.charging_sessions_card,
            self.discharging_sessions_card,
        ]
        for idx, card in enumerate(cards):
            grid.addWidget(card, idx // 4, idx % 4)

    def update_summary(self, summary: DashboardSummary) -> None:
        self.duration_card.set_value(
            format_duration(summary.total_monitoring_duration_s),
            f"{summary.total_samples} sample(s)",
        )
        self.decreases_card.set_value(
            str(summary.total_decreases) if summary.total_decreases is not None else NOT_AVAILABLE_TEXT
        )
        self.increases_card.set_value(
            str(summary.total_increases) if summary.total_increases is not None else NOT_AVAILABLE_TEXT
        )
        self.anomalies_card.set_value(str(summary.total_anomalies))
        if summary.total_anomalies > 0:
            self.anomalies_card.value_lbl.setStyleSheet("color: #ef4444;")
        else:
            self.anomalies_card.value_lbl.setStyleSheet("")

        self.fastest_drop_card.set_value(
            f"-{summary.fastest_observed_decrease_pts} pts"
            if summary.fastest_observed_decrease_pts is not None
            else NOT_AVAILABLE_TEXT
        )
        self.avg_rate_card.set_value(
            f"{summary.average_discharge_rate_pct_per_hr:.2f} %/hr"
            if summary.average_discharge_rate_pct_per_hr is not None
            else NOT_AVAILABLE_TEXT
        )
        self.charging_sessions_card.set_value(str(summary.total_charging_sessions))
        self.discharging_sessions_card.set_value(str(summary.total_discharging_sessions))
