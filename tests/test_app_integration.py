"""Phase 8 end-to-end integration tests: autostart, single instance, live controller flow, and CLI."""

from __future__ import annotations

from pathlib import Path
import uuid
import winreg

from PySide6 import QtWidgets

from app.battery.fake_reader import FakeBatteryReader
from app.config.settings import AppConfig
from app.core.enums import SessionEndReason
from app.core.models import BatteryReading
from app.database.queries import BatteryQueryRepository
from app.main import BatteryWatchController, parse_args
from app.services.startup import WindowsStartupManager


def test_autostart_launch_starts_monitoring_minimized_without_window(qtbot, tmp_path: Path) -> None:
    uid = uuid.uuid4().hex[:8]
    run_key = rf"Software\BatteryWatchTest_{uid}\Run"
    approved_key = rf"Software\BatteryWatchTest_{uid}\StartupApproved\Run"
    startup_mgr = WindowsStartupManager(
        run_key_path=run_key,
        approved_key_path=approved_key,
        expected_command=r'"C:\Test\BatteryWatch.exe" --minimized --autostart',
    )

    readings = [
        BatteryReading(
            ts_utc="2026-12-04T12:00:00.000Z",
            tz_offset_min=0,
            mono_ms=1000,
            percent=97,
            percent_source="Fake",
            ac_online=False,
            charging=False,
            discharging=True,
            remaining_mwh=70000,
            full_charge_mwh=73690,
            design_mwh=91200,
            voltage_mv=11800,
            rate_mw=-15000,
        ),
        BatteryReading(
            ts_utc="2026-12-04T12:00:01.000Z",
            tz_offset_min=0,
            mono_ms=2000,
            percent=95,
            percent_source="Fake",
            ac_online=False,
            charging=False,
            discharging=True,
            remaining_mwh=69950,
            full_charge_mwh=73690,
            design_mwh=91200,
            voltage_mv=11800,
            rate_mw=-15000,
        ),
    ]
    reader = FakeBatteryReader(readings, repeat_last=True)
    config = AppConfig.from_base_dir(base_dir=tmp_path, packaged=False)
    config.poll_interval_s = 0.1
    config.sample_flush_interval_s = 0.2

    qt_app = QtWidgets.QApplication.instance()
    assert qt_app is not None

    ctrl = BatteryWatchController(
        config=config,
        reader=reader,
        startup_manager=startup_mgr,
        single_instance_name=f"BW_IntTest_{uid}",
        minimized=True,
        autostart=True,
        enable_powercfg_import=False,
    )
    try:
        assert ctrl.start(qt_app) is True
        # Autostart launch must not show main window
        assert ctrl.main_window is not None
        assert ctrl.main_window.isVisible() is False

        # Second instance exits cleanly without disturbing the first
        dup_ctrl = BatteryWatchController(
            config=config,
            reader=FakeBatteryReader([]),
            startup_manager=startup_mgr,
            single_instance_name=f"BW_IntTest_{uid}",
            minimized=True,
            autostart=True,
            enable_powercfg_import=False,
        )
        assert dup_ctrl.start(qt_app) is False

        qtbot.waitUntil(lambda: len(BatteryQueryRepository(config.db_path).get_anomalies()) >= 1, timeout=4000)
    finally:
        ctrl.shutdown(end_reason=SessionEndReason.CLEAN_EXIT.value)
        startup_mgr.disable()
        for k in (
            approved_key,
            rf"Software\BatteryWatchTest_{uid}\StartupApproved",
            run_key,
            rf"Software\BatteryWatchTest_{uid}",
        ):
            try:
                winreg.DeleteKey(winreg.HKEY_CURRENT_USER, k)
            except OSError:
                pass

    repo = BatteryQueryRepository(config.db_path)
    anomalies = repo.get_anomalies()
    assert len(anomalies) == 1
    assert anomalies[0]["prev_percent"] == 97
    assert anomalies[0]["curr_percent"] == 95
    assert anomalies[0]["drop_points"] == 2
    assert repo.get_sessions()[0]["end_reason"] == SessionEndReason.CLEAN_EXIT.value


def test_parse_args_flags() -> None:
    ns = parse_args(["--minimized", "--autostart"])
    assert ns.minimized is True
    assert ns.autostart is True
    ns2 = parse_args(["--remove-startup"])
    assert ns2.remove_startup is True


def test_restart_preserves_prior_event_history_and_detects_cross_restart_drop(qtbot, tmp_path: Path) -> None:
    uid = uuid.uuid4().hex[:8]
    run_key = rf"Software\BatteryWatchTest_{uid}\Run"
    approved_key = rf"Software\BatteryWatchTest_{uid}\StartupApproved\Run"
    startup_mgr = WindowsStartupManager(
        run_key_path=run_key,
        approved_key_path=approved_key,
        expected_command=r'"C:\Test\BatteryWatch.exe" --minimized --autostart',
    )

    config = AppConfig.from_base_dir(base_dir=tmp_path, packaged=False)
    config.poll_interval_s = 0.1
    config.sample_flush_interval_s = 0.2

    qt_app = QtWidgets.QApplication.instance()
    assert qt_app is not None

    # Session 1: events from 3 hours ago (outside the live chart's default 1-hour window)
    old_readings = [
        BatteryReading(
            ts_utc="2025-01-01T08:00:00.000Z",
            tz_offset_min=0,
            mono_ms=1000,
            percent=90,
            ac_online=False,
            charging=False,
            discharging=True,
        ),
        BatteryReading(
            ts_utc="2025-01-01T08:00:01.000Z",
            tz_offset_min=0,
            mono_ms=2000,
            percent=86,
            ac_online=False,
            charging=False,
            discharging=True,
        ),
    ]
    ctrl1 = BatteryWatchController(
        config=config,
        reader=FakeBatteryReader(old_readings, repeat_last=True),
        startup_manager=startup_mgr,
        single_instance_name=f"BW_Restart1_{uid}",
        minimized=True,
        autostart=True,
        enable_powercfg_import=False,
    )
    try:
        assert ctrl1.start(qt_app) is True
        qtbot.waitUntil(lambda: len(BatteryQueryRepository(config.db_path).get_anomalies()) >= 1, timeout=4000)
    finally:
        ctrl1.shutdown(end_reason=SessionEndReason.SHUTDOWN.value)

    # Session 2: device restarted later; battery dropped 86% -> 82% across the restart
    new_readings = [
        BatteryReading(
            ts_utc="2025-01-01T12:00:00.000Z",
            tz_offset_min=0,
            mono_ms=500,
            percent=82,
            ac_online=False,
            charging=False,
            discharging=True,
        ),
    ]
    ctrl2 = BatteryWatchController(
        config=config,
        reader=FakeBatteryReader(new_readings, repeat_last=True),
        startup_manager=startup_mgr,
        single_instance_name=f"BW_Restart2_{uid}",
        minimized=False,
        autostart=False,
        enable_powercfg_import=False,
    )
    try:
        assert ctrl2.start(qt_app) is True
        qtbot.waitUntil(lambda: len(BatteryQueryRepository(config.db_path).get_anomalies()) >= 2, timeout=4000)
        assert ctrl2.main_window is not None
        ctrl2.main_window.refresh_from_callback()
        # Even with default 1-hour chart range, Event History and Anomaly Explanations show Session 1 + Session 2
        assert ctrl2.main_window.event_history.table.rowCount() >= 2
        assert ctrl2.main_window.anomaly_explanations.table.rowCount() >= 2
    finally:
        ctrl2.shutdown(end_reason=SessionEndReason.CLEAN_EXIT.value)
        startup_mgr.disable()
        for k in (
            approved_key,
            rf"Software\BatteryWatchTest_{uid}\StartupApproved",
            run_key,
            rf"Software\BatteryWatchTest_{uid}",
        ):
            try:
                winreg.DeleteKey(winreg.HKEY_CURRENT_USER, k)
            except OSError:
                pass

    anomalies = BatteryQueryRepository(config.db_path).get_anomalies()
    assert len(anomalies) == 2
    assert anomalies[1]["prev_percent"] == 86
    assert anomalies[1]["curr_percent"] == 82
    assert anomalies[1]["after_gap"] == 1
