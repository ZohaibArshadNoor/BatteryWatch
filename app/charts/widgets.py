"""PyQtGraph charts for BatteryWatch with display-only downsampling and theme support."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from PySide6 import QtCore, QtWidgets
import pyqtgraph as pg

from app.core.enums import EventType


def parse_ts_epoch(ts_utc: str) -> float:
    """Parse UTC ISO 8601 string into POSIX epoch seconds."""
    if ts_utc.endswith("Z"):
        ts_utc = ts_utc[:-1] + "+00:00"
    return datetime.fromisoformat(ts_utc).timestamp()


def downsample_xy(
    xs: list[float],
    ys: list[float],
    max_points: int = 2000,
) -> tuple[list[float], list[float]]:
    """Min-max bucket downsample for display only; never alters stored data."""
    n = len(xs)
    if n <= max_points or max_points < 4:
        return xs, ys

    buckets = max(1, max_points // 2)
    step = n / buckets
    out_x: list[float] = []
    out_y: list[float] = []
    for b in range(buckets):
        start = int(b * step)
        end = int((b + 1) * step)
        if b == buckets - 1:
            end = n
        if start >= end:
            continue
        slice_y = ys[start:end]
        slice_x = xs[start:end]
        min_idx = min(range(len(slice_y)), key=slice_y.__getitem__)
        max_idx = max(range(len(slice_y)), key=slice_y.__getitem__)
        if min_idx <= max_idx:
            out_x.append(slice_x[min_idx])
            out_y.append(slice_y[min_idx])
            if max_idx != min_idx:
                out_x.append(slice_x[max_idx])
                out_y.append(slice_y[max_idx])
        else:
            out_x.append(slice_x[max_idx])
            out_y.append(slice_y[max_idx])
            out_x.append(slice_x[min_idx])
            out_y.append(slice_y[min_idx])
    return out_x, out_y


def _style_plot(plot: pg.PlotWidget, dark: bool) -> None:
    bg = "#141820" if dark else "#ffffff"
    fg = "#d7deea" if dark else "#1f2937"
    grid_alpha = 0.2 if dark else 0.15
    plot.setBackground(bg)
    plot.showGrid(x=True, y=True, alpha=grid_alpha)
    for axis_name in ("bottom", "left"):
        ax = plot.getAxis(axis_name)
        ax.setPen(pg.mkPen(fg, width=1))
        ax.setTextPen(pg.mkPen(fg))


class LiveBatteryChart(QtWidgets.QWidget):
    """Live PyQtGraph percentage timeline with event markers and charging/discharging bands."""

    range_changed = QtCore.Signal(str)

    RANGE_SECONDS = {
        "15 min": 15 * 60,
        "1 hour": 3600,
        "6 hours": 6 * 3600,
        "24 hours": 24 * 3600,
        "7 days": 7 * 24 * 3600,
        "All": None,
    }

    def __init__(self, parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)
        self._dark = True

        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)

        toolbar = QtWidgets.QHBoxLayout()
        title = QtWidgets.QLabel("Live Battery Percentage & Events")
        title.setStyleSheet("font-weight: 600; font-size: 13px;")
        toolbar.addWidget(title)
        toolbar.addStretch(1)

        toolbar.addWidget(QtWidgets.QLabel("Range:"))
        self.range_combo = QtWidgets.QComboBox()
        self.range_combo.addItems(list(self.RANGE_SECONDS.keys()))
        self.range_combo.setCurrentText("1 hour")
        self.range_combo.currentTextChanged.connect(self.range_changed.emit)
        toolbar.addWidget(self.range_combo)

        self.reset_zoom_btn = QtWidgets.QPushButton("Reset Zoom")
        self.reset_zoom_btn.clicked.connect(self.reset_zoom)
        toolbar.addWidget(self.reset_zoom_btn)
        layout.addLayout(toolbar)

        date_axis = pg.DateAxisItem(orientation="bottom")
        self.plot = pg.PlotWidget(axisItems={"bottom": date_axis})
        self.plot.setMinimumHeight(260)
        self.plot.setYRange(0, 102, padding=0)
        self.plot.setLabel("left", "Percentage (%)")
        self.plot.setLabel("bottom", "Time")
        self.plot.setMouseEnabled(x=True, y=True)
        self.plot.addLegend(offset=(10, 10))

        self._pct_curve = self.plot.plot([], [], pen=pg.mkPen("#60a5fa", width=2), name="OS %")
        self._derived_curve = self.plot.plot(
            [], [], pen=pg.mkPen("#a78bfa", width=1.5, style=QtCore.Qt.PenStyle.DashLine), name="Derived %"
        )
        self._normal_scatter = pg.ScatterPlotItem(
            size=8, brush=pg.mkBrush("#22c55e"), pen=pg.mkPen("#14532d", width=1), name="Normal -1%"
        )
        self._increase_scatter = pg.ScatterPlotItem(
            size=8, brush=pg.mkBrush("#38bdf8"), pen=pg.mkPen("#0c4a6e", width=1), symbol="t1", name="Increase"
        )
        self._anomaly_scatter = pg.ScatterPlotItem(
            size=12, brush=pg.mkBrush("#ef4444"), pen=pg.mkPen("#ffffff", width=1.2), symbol="x", name="Anomaly"
        )
        self.plot.addItem(self._normal_scatter)
        self.plot.addItem(self._increase_scatter)
        self.plot.addItem(self._anomaly_scatter)

        self._band_items: list[pg.LinearRegionItem] = []
        layout.addWidget(self.plot, 1)
        self.set_theme(True)

    def selected_range_seconds(self) -> int | None:
        return self.RANGE_SECONDS.get(self.range_combo.currentText())

    def set_theme(self, dark: bool) -> None:
        self._dark = dark
        _style_plot(self.plot, dark)

    def reset_zoom(self) -> None:
        self.plot.enableAutoRange()
        self.plot.setYRange(0, 102, padding=0)

    def update_data(
        self,
        samples: list[dict[str, Any]],
        events: list[dict[str, Any]],
        charging_sessions: list[dict[str, Any]],
        discharging_sessions: list[dict[str, Any]],
    ) -> None:
        for item in self._band_items:
            self.plot.removeItem(item)
        self._band_items.clear()

        # Shaded bands for charging / discharging periods
        for cs in charging_sessions[-200:]:
            if cs.get("start_utc") and cs.get("end_utc"):
                try:
                    t0 = parse_ts_epoch(cs["start_utc"])
                    t1 = parse_ts_epoch(cs["end_utc"])
                    if t1 > t0:
                        reg = pg.LinearRegionItem(values=(t0, t1), movable=False, brush=pg.mkBrush(34, 197, 94, 24))
                        reg.setZValue(-10)
                        for line in reg.lines:
                            line.setPen(pg.mkPen(None))
                        self.plot.addItem(reg)
                        self._band_items.append(reg)
                except Exception:
                    pass

        for ds in discharging_sessions[-200:]:
            if ds.get("start_utc") and ds.get("end_utc"):
                try:
                    t0 = parse_ts_epoch(ds["start_utc"])
                    t1 = parse_ts_epoch(ds["end_utc"])
                    if t1 > t0:
                        reg = pg.LinearRegionItem(values=(t0, t1), movable=False, brush=pg.mkBrush(245, 158, 11, 20))
                        reg.setZValue(-10)
                        for line in reg.lines:
                            line.setPen(pg.mkPen(None))
                        self.plot.addItem(reg)
                        self._band_items.append(reg)
                except Exception:
                    pass

        xs: list[float] = []
        ys: list[float] = []
        d_xs: list[float] = []
        d_ys: list[float] = []
        for s in samples:
            if s.get("percent") is None:
                continue
            try:
                t = parse_ts_epoch(s["ts_utc"])
            except Exception:
                continue
            xs.append(t)
            ys.append(float(s["percent"]))
            if s.get("derived_percent") is not None:
                d_xs.append(t)
                d_ys.append(float(s["derived_percent"]))

        dx, dy = downsample_xy(xs, ys, max_points=2500)
        ddx, ddy = downsample_xy(d_xs, d_ys, max_points=2500)
        self._pct_curve.setData(dx, dy)
        self._derived_curve.setData(ddx, ddy)

        norm_x, norm_y = [], []
        inc_x, inc_y = [], []
        anom_x, anom_y = [], []
        for ev in events:
            if ev.get("curr_percent") is None:
                continue
            try:
                t = parse_ts_epoch(ev["ts_utc"])
            except Exception:
                continue
            y = float(ev["curr_percent"])
            et = ev.get("event_type")
            if et in (EventType.ABNORMAL_DECREASE.value, EventType.ABNORMAL_INCREASE.value):
                anom_x.append(t)
                anom_y.append(y)
            elif et == EventType.NORMAL_DECREASE.value:
                norm_x.append(t)
                norm_y.append(y)
            elif et == EventType.INCREASE.value:
                inc_x.append(t)
                inc_y.append(y)

        self._normal_scatter.setData(norm_x, norm_y)
        self._increase_scatter.setData(inc_x, inc_y)
        self._anomaly_scatter.setData(anom_x, anom_y)


class AnalysisChartsWidget(QtWidgets.QWidget):
    """Contains the 5 secondary diagnostic charts required by Section 7."""

    def __init__(self, parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)
        self._dark = True

        layout = QtWidgets.QGridLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(10)

        self.pct_plot = pg.PlotWidget(axisItems={"bottom": pg.DateAxisItem(orientation="bottom")})
        self.pct_plot.setTitle("1. Percentage Over Time (OS vs Derived)")
        self.pct_plot.setLabel("left", "%")
        self.pct_curve = self.pct_plot.plot([], [], pen=pg.mkPen("#60a5fa", width=2))
        self.pct_derived_curve = self.pct_plot.plot(
            [], [], pen=pg.mkPen("#a78bfa", width=1.5, style=QtCore.Qt.PenStyle.DashLine)
        )

        self.rate_plot = pg.PlotWidget(axisItems={"bottom": pg.DateAxisItem(orientation="bottom")})
        self.rate_plot.setTitle("2. Charge / Discharge Power Rate Over Time")
        self.rate_plot.setLabel("left", "mW")
        self.rate_curve = self.rate_plot.plot([], [], pen=pg.mkPen("#f59e0b", width=1.8))

        self.session_plot = pg.PlotWidget()
        self.session_plot.setTitle("3. Charging vs Discharging Sessions (Duration min)")
        self.session_plot.setLabel("left", "Minutes")
        self._chg_bars = pg.BarGraphItem(x=[], height=[], width=0.35, brush="#22c55e")
        self._dis_bars = pg.BarGraphItem(x=[], height=[], width=0.35, brush="#f59e0b")
        self.session_plot.addItem(self._chg_bars)
        self.session_plot.addItem(self._dis_bars)

        self.anom_plot = pg.PlotWidget(axisItems={"bottom": pg.DateAxisItem(orientation="bottom")})
        self.anom_plot.setTitle("4. Anomalies Over Time (Drop Points)")
        self.anom_plot.setLabel("left", "Drop (pts)")
        self.anom_scatter = pg.ScatterPlotItem(size=10, brush=pg.mkBrush("#ef4444"), pen=pg.mkPen("#ffffff"))
        self.anom_plot.addItem(self.anom_scatter)

        self.cap_stack = QtWidgets.QStackedWidget()
        self.cap_plot = pg.PlotWidget(axisItems={"bottom": pg.DateAxisItem(orientation="bottom")})
        self.cap_plot.setTitle("5. Reported Capacity Over Time (mWh)")
        self.cap_plot.setLabel("left", "mWh")
        self.cap_plot.addLegend(offset=(10, 10))
        self.cap_rem_curve = self.cap_plot.plot([], [], pen=pg.mkPen("#38bdf8", width=2), name="Remaining mWh")
        self.cap_fcc_curve = self.cap_plot.plot([], [], pen=pg.mkPen("#22c55e", width=2), name="Full Charge mWh")
        self.cap_unavail_label = QtWidgets.QLabel(
            "Reported capacity is not available on this device / in the selected range."
        )
        self.cap_unavail_label.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        self.cap_unavail_label.setWordWrap(True)
        self.cap_stack.addWidget(self.cap_plot)
        self.cap_stack.addWidget(self.cap_unavail_label)

        for p in (self.pct_plot, self.rate_plot, self.session_plot, self.anom_plot, self.cap_plot):
            p.setMinimumHeight(200)

        layout.addWidget(self.pct_plot, 0, 0)
        layout.addWidget(self.rate_plot, 0, 1)
        layout.addWidget(self.session_plot, 1, 0)
        layout.addWidget(self.anom_plot, 1, 1)
        layout.addWidget(self.cap_stack, 2, 0, 1, 2)
        self.set_theme(True)

    def set_theme(self, dark: bool) -> None:
        self._dark = dark
        for p in (self.pct_plot, self.rate_plot, self.session_plot, self.anom_plot, self.cap_plot):
            _style_plot(p, dark)

    def update_data(
        self,
        samples: list[dict[str, Any]],
        anomalies: list[dict[str, Any]],
        charging_sessions: list[dict[str, Any]],
        discharging_sessions: list[dict[str, Any]],
    ) -> None:
        px, py, dpx, dpy = [], [], [], []
        rx, ry = [], []
        cx, cy, fx, fy = [], [], [], []

        for s in samples:
            try:
                t = parse_ts_epoch(s["ts_utc"])
            except Exception:
                continue
            if s.get("percent") is not None:
                px.append(t)
                py.append(float(s["percent"]))
            if s.get("derived_percent") is not None:
                dpx.append(t)
                dpy.append(float(s["derived_percent"]))
            if s.get("rate_mw") is not None:
                rx.append(t)
                ry.append(float(s["rate_mw"]))
            if s.get("remaining_mwh") is not None:
                cx.append(t)
                cy.append(float(s["remaining_mwh"]))
            if s.get("full_charge_mwh") is not None:
                fx.append(t)
                fy.append(float(s["full_charge_mwh"]))

        self.pct_curve.setData(*downsample_xy(px, py, 2000))
        self.pct_derived_curve.setData(*downsample_xy(dpx, dpy, 2000))
        self.rate_curve.setData(*downsample_xy(rx, ry, 2000))

        # Session comparison bars
        chg_heights = [round(float(c["duration_s"]) / 60.0, 2) for c in charging_sessions if c.get("duration_s") is not None]
        dis_heights = [round(float(d["duration_s"]) / 60.0, 2) for d in discharging_sessions if d.get("duration_s") is not None]
        self._chg_bars.setOpts(x=[i - 0.18 for i in range(len(chg_heights))], height=chg_heights)
        self._dis_bars.setOpts(x=[i + 0.18 for i in range(len(dis_heights))], height=dis_heights)

        ax, ay = [], []
        for a in anomalies:
            try:
                ax.append(parse_ts_epoch(a["ts_utc"]))
                ay.append(float(a["drop_points"]))
            except Exception:
                continue
        self.anom_scatter.setData(ax, ay)

        if not cx and not fx:
            self.cap_stack.setCurrentWidget(self.cap_unavail_label)
        else:
            self.cap_stack.setCurrentWidget(self.cap_plot)
            self.cap_rem_curve.setData(*downsample_xy(cx, cy, 2000))
            self.cap_fcc_curve.setData(*downsample_xy(fx, fy, 2000))
