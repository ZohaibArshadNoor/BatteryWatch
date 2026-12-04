"""Tests for Phase 1: battery readers, models, powercfg parser, and monitoring loop."""

from __future__ import annotations

import pytest

from app.battery.fake_reader import FakeBatteryReader
from app.battery.powercfg_importer import parse_battery_report_xml
from app.battery.windows_reader import WindowsBatteryReader
from app.core.enums import GapCause, MonitoringState
from app.core.models import (
    BatteryReading,
    compute_derived_current_ma,
    compute_derived_percent,
)
from app.monitoring.monitor import BatteryMonitor
from app.monitoring.power_events import (
    PBT_APMRESUMEAUTOMATIC,
    PBT_APMSUSPEND,
    WM_ENDSESSION,
    WM_POWERBROADCAST,
    WM_QUERYENDSESSION,
    Win32PowerEventDispatcher,
    classify_win32_message,
)


def test_derived_metrics_are_null_when_inputs_missing() -> None:
    assert compute_derived_percent(None, 73690) is None
    assert compute_derived_percent(25000, None) is None
    assert compute_derived_percent(25000, 0) is None
    assert compute_derived_percent(36845, 73690) == pytest.approx(50.0, abs=0.01)

    assert compute_derived_current_ma(None, 12000) is None
    assert compute_derived_current_ma(24000, None) is None
    assert compute_derived_current_ma(24000, 0) is None
    assert compute_derived_current_ma(24000, 12000) == pytest.approx(2000.0, abs=0.01)


def test_powercfg_xml_parser_extracts_static_and_history() -> None:
    xml_text = """<?xml version="1.0" encoding="utf-8"?>
    <BatteryReport xmlns="http://schemas.microsoft.com/battery/2012">
      <Batteries>
        <Battery>
          <Id>DELL 5XJ28</Id>
          <Manufacturer>LGC-LGC8.33</Manufacturer>
          <SerialNumber>1210</SerialNumber>
          <ManufactureDate></ManufactureDate>
          <Chemistry>LION</Chemistry>
          <DesignCapacity>91200</DesignCapacity>
          <FullChargeCapacity>73690</FullChargeCapacity>
          <CycleCount>0</CycleCount>
        </Battery>
      </Batteries>
      <RecentUsage><UsageEntry /><UsageEntry /></RecentUsage>
      <History>
        <HistoryEntry StartDate="2026-12-01T19:00:00Z" EndDate="2026-12-02T18:59:59Z"
                      DesignCapacity="91200" FullChargeCapacity="74929" CycleCount="0" />
      </History>
    </BatteryReport>"""

    report = parse_battery_report_xml(xml_text, imported_utc="2026-12-04T17:46:48.000Z")
    assert report.error is None
    assert report.static_info is not None
    assert report.static_info.device_name == "DELL 5XJ28"
    assert report.static_info.design_mwh == 91200
    assert report.static_info.full_charge_mwh == 73690
    assert report.static_info.manufacture_date is None
    assert report.recent_usage_count == 2
    assert len(report.history) == 1
    assert report.history[0].full_charge_mwh == 74929


def test_monitor_handles_failed_reads_without_crashing() -> None:
    reader = FakeBatteryReader([
        RuntimeError("WMI temporarily unavailable"),
        BatteryReading(
            ts_utc="2026-12-04T10:00:01.000Z",
            tz_offset_min=300,
            mono_ms=1500,
            percent=88,
            percent_source="Fake",
        ),
    ])
    samples: list[BatteryReading] = []
    logs: list[tuple[str, str, str]] = []

    monitor = BatteryMonitor(
        reader=reader,
        startup_retry_max_attempts=3,
        startup_retry_base_delay_s=0.0,
        on_sample=lambda r, after_gap, gap: samples.append(r),
        on_log=lambda lvl, mod, msg: logs.append((lvl, mod, msg)),
    )
    reading = monitor.poll_once()
    assert reading is not None
    assert reading.percent == 88
    assert len(samples) == 1
    assert any("Early startup read failed" in msg for _, _, msg in logs)


def test_monitor_records_error_sample_when_all_retries_fail() -> None:
    reader = FakeBatteryReader([
        OSError("driver error 1"),
        OSError("driver error 2"),
    ])
    samples: list[BatteryReading] = []
    monitor = BatteryMonitor(
        reader=reader,
        startup_retry_max_attempts=2,
        startup_retry_base_delay_s=0.0,
        on_sample=lambda r, after_gap, gap: samples.append(r),
    )
    reading = monitor.poll_once()
    assert reading is not None
    assert reading.percent is None
    assert reading.read_error is not None
    assert monitor.state == MonitoringState.ERROR
    assert len(samples) == 1


def test_monitor_detects_sleep_and_unknown_gaps() -> None:
    r1 = BatteryReading(ts_utc="2026-12-04T10:00:00.000Z", tz_offset_min=0, mono_ms=1000, percent=95)
    r2 = BatteryReading(ts_utc="2026-12-04T10:05:00.000Z", tz_offset_min=0, mono_ms=301000, percent=90)
    r3 = BatteryReading(ts_utc="2026-12-04T10:05:10.000Z", tz_offset_min=0, mono_ms=311000, percent=89)

    reader = FakeBatteryReader([r1, r2, r3])
    gaps = []
    after_flags = []
    power_events = []

    monitor = BatteryMonitor(
        reader=reader,
        gap_threshold_s=3.0,
        on_sample=lambda r, after_gap, gap: after_flags.append(after_gap),
        on_gap=lambda g: gaps.append(g),
        on_power_event=lambda et, ts, tz, det: power_events.append((et, ts)),
    )
    monitor.poll_once()
    monitor.notify_suspend(ts_utc="2026-12-04T10:00:02.000Z", mono_ms=3000)
    monitor.notify_resume(ts_utc="2026-12-04T10:04:59.000Z", mono_ms=300000)
    monitor.poll_once()
    monitor.poll_once()

    assert len(gaps) == 2
    assert gaps[0].cause == GapCause.SLEEP.value
    assert gaps[1].cause == GapCause.UNKNOWN.value
    assert after_flags == [False, True, True]
    assert [et for et, _ in power_events] == ["sleep", "resume"]


def test_win32_message_classifier_and_dispatcher() -> None:
    assert classify_win32_message(WM_POWERBROADCAST, PBT_APMSUSPEND) == "suspend"
    assert classify_win32_message(WM_POWERBROADCAST, PBT_APMRESUMEAUTOMATIC) == "resume"
    assert classify_win32_message(WM_QUERYENDSESSION, 1) == "query_end_session"
    assert classify_win32_message(WM_ENDSESSION, 1) == "end_session"

    seen: list[str] = []
    disp = Win32PowerEventDispatcher(
        on_suspend=lambda: seen.append("suspend"),
        on_resume=lambda: seen.append("resume"),
        on_end_session=lambda: seen.append("end_session"),
    )
    disp.handle_message(WM_POWERBROADCAST, PBT_APMSUSPEND)
    disp.handle_message(WM_POWERBROADCAST, PBT_APMRESUMEAUTOMATIC)
    disp.handle_message(WM_ENDSESSION, 1)
    assert seen == ["suspend", "resume", "end_session"]


def test_windows_battery_reader_live_smoke() -> None:
    """Verify the real WindowsBatteryReader works on this Windows 10 laptop."""
    reader = WindowsBatteryReader()
    try:
        reading = reader.read()
        assert reading.percent is not None
        assert 0 <= reading.percent <= 100
        assert reading.percent_source == "GetSystemPowerStatus"
        assert reading.read_error is None
        static_info = reader.read_static_info()
        assert static_info is not None
        assert static_info.design_mwh is not None
    finally:
        reader.close()
