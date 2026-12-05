"""Main PySide6 dashboard window for BatteryWatch."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from PySide6 import QtCore, QtGui, QtWidgets

from app.analytics.summary import DashboardSummary, compute_battery_health_pct
from app.charts.widgets import AnalysisChartsWidget, LiveBatteryChart
from app.core.enums import APP_NAME, APP_VERSION, MonitoringState, NOT_AVAILABLE_TEXT
from app.ui.anomaly_explanations import AnomalyExplanationsWidget
from app.ui.event_history import EventHistoryWidget
from app.ui.themes import build_stylesheet


def format_duration_hms(seconds: float | None) -> str:
    if seconds is None:
        return NOT_AVAILABLE_TEXT
    total = max(0, int(round(seconds)))
    hrs, rem = divmod(total, 3600)
    mins, secs = divmod(rem, 60)
    return f"{hrs}h {mins:02d}m {secs:02d}s"


def _make_metric_card(title: str, initial_value: str = NOT_AVAILABLE_TEXT) -> tuple[QtWidgets.QFrame, QtWidgets.QLabel]:
    card = QtWidgets.QFrame()
    card.setObjectName("Card")
    vbox = QtWidgets.QVBoxLayout(card)
    vbox.setContentsMargins(10, 8, 10, 8)
    vbox.setSpacing(4)
    title_lbl = QtWidgets.QLabel(title)
    title_lbl.setObjectName("MutedLabel")
    value_lbl = QtWidgets.QLabel(initial_value)
    value_lbl.setObjectName("CardValueLabel")
    value_lbl.setWordWrap(True)
    vbox.addWidget(title_lbl)
    vbox.addWidget(value_lbl)
    return card, value_lbl


class MainWindow(QtWidgets.QMainWindow):
    """BatteryWatch desktop dashboard (reads from read-only repository; never blocks GUI)."""

    pause_toggled = QtCore.Signal(bool)
    export_requested = QtCore.Signal()
    backup_requested = QtCore.Signal()
    theme_toggled = QtCore.Signal(bool)
    autostart_toggled = QtCore.Signal(bool)
    exit_requested = QtCore.Signal()

    def __init__(
        self,
        refresh_callback: Callable[[int | None], dict[str, Any]] | None = None,
        dark_theme: bool = True,
        autostart_enabled: bool = True,
        hide_on_close: bool = True,
        parent: QtWidgets.QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._refresh_callback = refresh_callback
        self._dark_theme = dark_theme
        self._autostart_enabled = autostart_enabled
        self._hide_on_close = hide_on_close
        self._force_quit = False
        self._paused = False

        self.setWindowTitle(f"{APP_NAME} v{APP_VERSION}")
        self.resize(1240, 820)

        self._build_ui()
        self.apply_theme(dark_theme)

        self._refresh_timer = QtCore.QTimer(self)
        self._refresh_timer.setInterval(1000)
        self._refresh_timer.timeout.connect(self.refresh_from_callback)

    def _build_ui(self) -> None:
        central = QtWidgets.QWidget()
        root = QtWidgets.QVBoxLayout(central)
        root.setContentsMargins(10, 10, 10, 10)
        root.setSpacing(10)

        # Top toolbar
        toolbar = QtWidgets.QHBoxLayout()
        header = QtWidgets.QLabel(f"{APP_NAME} — Dell XPS 15 7590 Battery Monitor")
        header.setStyleSheet("font-size: 16px; font-weight: 700;")
        toolbar.addWidget(header)
        toolbar.addStretch(1)

        self.autostart_cb = QtWidgets.QCheckBox("Start with Windows")
        self.autostart_cb.setChecked(self._autostart_enabled)
        self.autostart_cb.toggled.connect(self.autostart_toggled.emit)
        toolbar.addWidget(self.autostart_cb)

        self.pause_btn = QtWidgets.QPushButton("Pause Monitoring")
        self.pause_btn.clicked.connect(self._on_pause_clicked)
        toolbar.addWidget(self.pause_btn)

        self.backup_btn = QtWidgets.QPushButton("Backup DB")
        self.backup_btn.clicked.connect(self.backup_requested.emit)
        toolbar.addWidget(self.backup_btn)

        self.export_btn = QtWidgets.QPushButton("Export Excel / CSV")
        self.export_btn.clicked.connect(self.export_requested.emit)
        toolbar.addWidget(self.export_btn)

        self.theme_btn = QtWidgets.QPushButton("Light Theme" if self._dark_theme else "Dark Theme")
        self.theme_btn.clicked.connect(self._on_theme_clicked)
        toolbar.addWidget(self.theme_btn)
        root.addLayout(toolbar)

        # Notice banner (e.g., DB recovery notice)
        self.notice_label = QtWidgets.QLabel("")
        self.notice_label.setWordWrap(True)
        self.notice_label.setStyleSheet("color: #f59e0b; font-weight: 600;")
        self.notice_label.hide()
        root.addWidget(self.notice_label)

        # Main status cards (Section 7)
        status_grid = QtWidgets.QGridLayout()
        status_grid.setSpacing(8)
        self._status_labels: dict[str, QtWidgets.QLabel] = {}
        status_specs = [
            ("percent", "Current Battery % (Reported)"),
            ("power_state", "Power State"),
            ("ac_status", "AC Status"),
            ("health", "Battery Health (Full / Design)"),
            ("voltage", "Voltage"),
            ("capacity", "Capacity (Remaining / Full)"),
            ("est_runtime", "Est. Remaining (Windows estimate)"),
            ("monitoring", "Monitoring Status"),
        ]
        for idx, (key, title) in enumerate(status_specs):
            card, lbl = _make_metric_card(title)
            if key == "percent":
                lbl.setObjectName("BigValueLabel")
            self._status_labels[key] = lbl
            status_grid.addWidget(card, idx // 4, idx % 4)
        root.addLayout(status_grid)

        # Tabs
        self.tabs = QtWidgets.QTabWidget()

        # Tab 1: Live Dashboard (summary cards + live chart)
        live_tab = QtWidgets.QWidget()
        live_layout = QtWidgets.QVBoxLayout(live_tab)
        summary_grid = QtWidgets.QGridLayout()
        summary_grid.setSpacing(8)
        self._summary_labels: dict[str, QtWidgets.QLabel] = {}
        summary_specs = [
            ("duration", "Monitoring Duration"),
            ("decreases", "Total Decreases"),
            ("increases", "Total Increases"),
            ("anomalies", "Anomalies"),
            ("fastest", "Fastest Drop"),
            ("avg_rate", "Avg Discharge Rate"),
            ("chg_sessions", "Charging Sessions"),
            ("dis_sessions", "Discharging Sessions"),
        ]
        for idx, (key, title) in enumerate(summary_specs):
            card, lbl = _make_metric_card(title)
            if key == "anomalies":
                lbl.setStyleSheet("color: #ef4444;")
            self._summary_labels[key] = lbl
            summary_grid.addWidget(card, idx // 4, idx % 4)
        live_layout.addLayout(summary_grid)

        self.live_chart = LiveBatteryChart()
        self.live_chart.range_changed.connect(lambda _: self.refresh_from_callback())
        live_layout.addWidget(self.live_chart, 1)
        self.tabs.addTab(live_tab, "Live Dashboard")

        # Tab 2: Analysis Charts
        self.analysis_charts = AnalysisChartsWidget()
        self.tabs.addTab(self.analysis_charts, "Analysis Charts")

        # Tab 3: Event History
        self.event_history = EventHistoryWidget()
        self.tabs.addTab(self.event_history, "Event History")

        # Tab 4: Anomaly Explanations
        self.anomaly_explanations = AnomalyExplanationsWidget()
        self.tabs.addTab(self.anomaly_explanations, "Anomaly Explanations")

        # Tab 4: Gaps & Diagnostics
        diag_tab = QtWidgets.QWidget()
        diag_layout = QtWidgets.QVBoxLayout(diag_tab)
        diag_layout.addWidget(QtWidgets.QLabel("Recorded Monitoring Gaps (never filled with invented readings)"))
        self.gaps_table = QtWidgets.QTableWidget(0, 4)
        self.gaps_table.setHorizontalHeaderLabels(["Gap Start (UTC)", "Gap End (UTC)", "Duration (s)", "Cause"])
        self.gaps_table.horizontalHeader().setStretchLastSection(True)
        self.gaps_table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        diag_layout.addWidget(self.gaps_table, 1)

        diag_layout.addWidget(QtWidgets.QLabel("Recent Application Logs"))
        self.logs_table = QtWidgets.QTableWidget(0, 4)
        self.logs_table.setHorizontalHeaderLabels(["Timestamp (UTC)", "Level", "Module", "Message"])
        self.logs_table.horizontalHeader().setStretchLastSection(True)
        self.logs_table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        diag_layout.addWidget(self.logs_table, 1)
        self.tabs.addTab(diag_tab, "Gaps & Logs")

        root.addWidget(self.tabs, 1)
        self.setCentralWidget(central)

    def start_auto_refresh(self) -> None:
        self.refresh_from_callback()
        self._refresh_timer.start()

    def stop_auto_refresh(self) -> None:
        self._refresh_timer.stop()

    def set_force_quit(self, force: bool = True) -> None:
        self._force_quit = force

    def set_notice(self, message: str | None) -> None:
        if message:
            self.notice_label.setText(message)
            self.notice_label.show()
        else:
            self.notice_label.hide()

    def set_autostart_checked(self, checked: bool) -> None:
        self.autostart_cb.blockSignals(True)
        self.autostart_cb.setChecked(checked)
        self.autostart_cb.blockSignals(False)

    def set_paused_state(self, paused: bool) -> None:
        self._paused = paused
        self.pause_btn.setText("Resume Monitoring" if paused else "Pause Monitoring")

    def _on_pause_clicked(self) -> None:
        self._paused = not self._paused
        self.set_paused_state(self._paused)
        self.pause_toggled.emit(self._paused)

    def _on_theme_clicked(self) -> None:
        self.apply_theme(not self._dark_theme)
        self.theme_toggled.emit(self._dark_theme)

    def apply_theme(self, dark: bool) -> None:
        self._dark_theme = dark
        self.setStyleSheet(build_stylesheet(dark))
        self.theme_btn.setText("Light Theme" if dark else "Dark Theme")
        self.live_chart.set_theme(dark)
        self.analysis_charts.set_theme(dark)

    def refresh_from_callback(self) -> None:
        if self._refresh_callback is None:
            return
        range_s = self.live_chart.selected_range_seconds()
        payload = self._refresh_callback(range_s)
        self.update_dashboard(
            latest_sample=payload.get("latest_sample"),
            monitoring_state=payload.get("monitoring_state", MonitoringState.RUNNING),
            summary=payload.get("summary"),
            samples=payload.get("samples", []),
            events=payload.get("events", []),
            anomalies=payload.get("anomalies", []),
            charging_sessions=payload.get("charging_sessions", []),
            discharging_sessions=payload.get("discharging_sessions", []),
            gaps=payload.get("gaps", []),
            logs=payload.get("logs", []),
            all_events=payload.get("all_events"),
            all_anomalies=payload.get("all_anomalies"),
            all_gaps=payload.get("all_gaps"),
        )

    def update_dashboard(
        self,
        latest_sample: dict[str, Any] | None,
        monitoring_state: MonitoringState,
        summary: DashboardSummary | None,
        samples: list[dict[str, Any]],
        events: list[dict[str, Any]],
        anomalies: list[dict[str, Any]],
        charging_sessions: list[dict[str, Any]],
        discharging_sessions: list[dict[str, Any]],
        gaps: list[dict[str, Any]] | None = None,
        logs: list[dict[str, Any]] | None = None,
        all_events: list[dict[str, Any]] | None = None,
        all_anomalies: list[dict[str, Any]] | None = None,
        all_gaps: list[dict[str, Any]] | None = None,
    ) -> None:
        self._update_status_area(latest_sample, monitoring_state)
        self._update_summary_cards(summary)
        self.live_chart.update_data(samples, events, charging_sessions, discharging_sessions)
        self.analysis_charts.update_data(samples, anomalies, charging_sessions, discharging_sessions)
        self.event_history.set_events(all_events if all_events is not None else events)
        self.anomaly_explanations.set_anomalies(all_anomalies if all_anomalies is not None else anomalies)
        display_gaps = all_gaps if all_gaps is not None else gaps
        if display_gaps is not None:
            self._update_gaps_table(display_gaps)
        if logs is not None:
            self._update_logs_table(logs)

    def _update_status_area(self, s: dict[str, Any] | None, state: MonitoringState) -> None:
        if s is None:
            for k in self._status_labels:
                self._status_labels[k].setText(NOT_AVAILABLE_TEXT)
            self._status_labels["monitoring"].setText(state.value.title())
            return

        pct = s.get("percent")
        dpct = s.get("derived_percent")
        if pct is not None and dpct is not None:
            self._status_labels["percent"].setText(f"{pct}% (derived {dpct:.1f}%)")
        elif pct is not None:
            self._status_labels["percent"].setText(f"{pct}%")
        else:
            self._status_labels["percent"].setText(NOT_AVAILABLE_TEXT)

        chg = s.get("charging")
        dis = s.get("discharging")
        if chg:
            pstate = "Charging"
        elif dis:
            pstate = "Discharging"
        elif chg is False and dis is False:
            pstate = "Idle"
        else:
            pstate = NOT_AVAILABLE_TEXT
        self._status_labels["power_state"].setText(pstate)

        ac = s.get("ac_online")
        self._status_labels["ac_status"].setText(
            NOT_AVAILABLE_TEXT if ac is None else ("Plugged in (AC)" if ac else "On Battery")
        )

        fcc = s.get("full_charge_mwh")
        des = s.get("design_mwh")
        health = compute_battery_health_pct(fcc, des)
        self._status_labels["health"].setText(f"{health:.2f}%" if health is not None else NOT_AVAILABLE_TEXT)

        volt = s.get("voltage_mv")
        self._status_labels["voltage"].setText(f"{volt} mV ({volt / 1000:.2f} V)" if volt is not None else NOT_AVAILABLE_TEXT)

        rem = s.get("remaining_mwh")
        if rem is not None and fcc is not None:
            cap_str = f"{rem} / {fcc} mWh"
        elif rem is not None:
            cap_str = f"{rem} / {NOT_AVAILABLE_TEXT}"
        elif fcc is not None:
            cap_str = f"{NOT_AVAILABLE_TEXT} / {fcc} mWh"
        else:
            cap_str = NOT_AVAILABLE_TEXT
        self._status_labels["capacity"].setText(cap_str)

        est = s.get("est_runtime_sec")
        self._status_labels["est_runtime"].setText(
            format_duration_hms(est) if est is not None else NOT_AVAILABLE_TEXT
        )

        last_ts = s.get("ts_utc", "")
        self._status_labels["monitoring"].setText(f"{state.value.title()} ({last_ts})")

    def _update_summary_cards(self, summary: DashboardSummary | None) -> None:
        if summary is None:
            for lbl in self._summary_labels.values():
                lbl.setText(NOT_AVAILABLE_TEXT)
            return

        self._summary_labels["duration"].setText(format_duration_hms(summary.total_monitoring_duration_s))
        self._summary_labels["decreases"].setText(
            str(summary.total_decreases) if summary.total_decreases is not None else NOT_AVAILABLE_TEXT
        )
        self._summary_labels["increases"].setText(
            str(summary.total_increases) if summary.total_increases is not None else NOT_AVAILABLE_TEXT
        )
        self._summary_labels["anomalies"].setText(str(summary.total_anomalies))
        self._summary_labels["fastest"].setText(
            f"-{summary.fastest_observed_decrease_pts} pts"
            if summary.fastest_observed_decrease_pts is not None
            else NOT_AVAILABLE_TEXT
        )
        self._summary_labels["avg_rate"].setText(
            f"{summary.average_discharge_rate_pct_per_hr:.2f} %/hr"
            if summary.average_discharge_rate_pct_per_hr is not None
            else NOT_AVAILABLE_TEXT
        )
        self._summary_labels["chg_sessions"].setText(str(summary.total_charging_sessions))
        self._summary_labels["dis_sessions"].setText(str(summary.total_discharging_sessions))

    def _update_gaps_table(self, gaps: list[dict[str, Any]]) -> None:
        self.gaps_table.setRowCount(len(gaps))
        for row, g in enumerate(gaps):
            self.gaps_table.setItem(row, 0, QtWidgets.QTableWidgetItem(str(g.get("gap_start_utc", ""))))
            self.gaps_table.setItem(row, 1, QtWidgets.QTableWidgetItem(str(g.get("gap_end_utc", ""))))
            self.gaps_table.setItem(row, 2, QtWidgets.QTableWidgetItem(str(g.get("duration_s", ""))))
            self.gaps_table.setItem(row, 3, QtWidgets.QTableWidgetItem(str(g.get("cause", ""))))

    def _update_logs_table(self, logs: list[dict[str, Any]]) -> None:
        self.logs_table.setRowCount(len(logs))
        for row, lg in enumerate(logs):
            self.logs_table.setItem(row, 0, QtWidgets.QTableWidgetItem(str(lg.get("ts_utc", ""))))
            self.logs_table.setItem(row, 1, QtWidgets.QTableWidgetItem(str(lg.get("level", ""))))
            self.logs_table.setItem(row, 2, QtWidgets.QTableWidgetItem(str(lg.get("module", ""))))
            self.logs_table.setItem(row, 3, QtWidgets.QTableWidgetItem(str(lg.get("message", ""))))

    def closeEvent(self, event: QtGui.QCloseEvent) -> None:
        if self._hide_on_close and not self._force_quit:
            event.ignore()
            self.hide()
            return
        super().closeEvent(event)
