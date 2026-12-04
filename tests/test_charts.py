"""Tests for Phase 5 part 1: PyQtGraph charts and downsampling."""

from __future__ import annotations

from app.charts.widgets import AnalysisChartsWidget, LiveBatteryChart, downsample_xy


def test_downsample_xy_preserves_bounds_and_limits_count() -> None:
    xs = [float(i) for i in range(10000)]
    ys = [float(i % 100) for i in range(10000)]
    dx, dy = downsample_xy(xs, ys, max_points=500)
    assert len(dx) <= 500
    assert len(dx) == len(dy)
    assert min(dy) == 0.0
    assert max(dy) == 99.0


def test_charts_render_and_handle_missing_capacity(qtbot) -> None:
    live = LiveBatteryChart()
    qtbot.addWidget(live)
    samples = [
        {"ts_utc": "2026-12-04T10:00:00.000Z", "percent": 95, "derived_percent": 94.8, "rate_mw": -12000, "remaining_mwh": None, "full_charge_mwh": None},
        {"ts_utc": "2026-12-04T10:00:01.000Z", "percent": 91, "derived_percent": 94.7, "rate_mw": -12100, "remaining_mwh": None, "full_charge_mwh": None},
    ]
    events = [
        {"ts_utc": "2026-12-04T10:00:01.000Z", "curr_percent": 91, "event_type": "abnormal_decrease"},
    ]
    live.update_data(samples, events, [], [])
    assert live.selected_range_seconds() == 3600

    analysis = AnalysisChartsWidget()
    qtbot.addWidget(analysis)
    analysis.update_data(samples, [{"ts_utc": "2026-12-04T10:00:01.000Z", "drop_points": 4}], [], [])
    # When capacity data is absent, cap_stack shows the unavailable notice widget
    assert analysis.cap_stack.currentWidget() is analysis.cap_unavail_label

    # When capacity data arrives, cap_stack switches back to the plot
    samples_with_cap = [
        {"ts_utc": "2026-12-04T10:00:00.000Z", "percent": 95, "remaining_mwh": 70000, "full_charge_mwh": 73690},
    ]
    analysis.update_data(samples_with_cap, [], [], [])
    assert analysis.cap_stack.currentWidget() is analysis.cap_plot
