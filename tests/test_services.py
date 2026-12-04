"""Tests for Phase 6 services: startup registry (test key), single instance, tray, and shutdown."""

from __future__ import annotations

from pathlib import Path
import uuid
import winreg

from app.core.enums import SessionEndReason
from app.core.models import BatteryReading
from app.database.queries import BatteryQueryRepository
from app.database.writer import DatabaseWriter
from app.monitoring.power_events import WM_ENDSESSION, Win32PowerEventDispatcher
from app.services.single_instance import SingleInstanceGuard
from app.services.startup import WindowsStartupManager, build_startup_command
from app.services.tray import TrayController


def _cleanup_test_key(subkey: str) -> None:
    try:
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, subkey)
    except OSError:
        pass


def test_startup_registration_create_repair_remove_and_owner_disabled(tmp_path: Path) -> None:
    uid = uuid.uuid4().hex[:8]
    base_test_key = rf"Software\BatteryWatchTest_{uid}"
    run_key = rf"{base_test_key}\Run"
    approved_key = rf"{base_test_key}\StartupApproved\Run"

    expected_cmd = build_startup_command(
        executable_path=Path(r"C:\Apps\BatteryWatch\BatteryWatch.exe"),
        packaged=True,
    )
    mgr = WindowsStartupManager(
        value_name="BatteryWatch",
        run_key_path=run_key,
        approved_key_path=approved_key,
        expected_command=expected_cmd,
    )
    try:
        # 1. First run creates registration
        status, changed = mgr.sync_on_launch(setting_enabled=True, is_first_run=True)
        assert changed is True
        assert status.registered is True
        assert status.effective_enabled is True
        assert status.registered_command == expected_cmd

        # 2. If executable moved (stale path in Run key), sync_on_launch repairs it
        mgr.enable(r'"C:\OldPath\BatteryWatch.exe" --minimized --autostart')
        repaired_status, repaired = mgr.sync_on_launch(setting_enabled=True, is_first_run=False)
        assert repaired is True
        assert repaired_status.registered_command == expected_cmd

        # 3. If owner disabled in Task Manager (StartupApproved = 0x03...), respect it and do not re-enable
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, approved_key, 0, winreg.KEY_SET_VALUE) as k:
            winreg.SetValueEx(k, "BatteryWatch", 0, winreg.REG_BINARY, b"\x03" + b"\x00" * 11)
        mgr.disable()
        disabled_status, touched = mgr.sync_on_launch(setting_enabled=True, is_first_run=False)
        assert touched is False
        assert disabled_status.owner_disabled is True
        assert disabled_status.effective_enabled is False
        assert mgr.get_registered_command() is None

        # 4. Removal works cleanly
        mgr.enable()
        assert mgr.disable() is True
        assert mgr.disable() is False
    finally:
        _cleanup_test_key(approved_key)
        _cleanup_test_key(rf"{base_test_key}\StartupApproved")
        _cleanup_test_key(run_key)
        _cleanup_test_key(base_test_key)


def test_single_instance_blocks_second_instance_and_signals_first(qtbot) -> None:
    import threading

    name = f"BatteryWatch_Test_{uuid.uuid4().hex[:8]}"
    first = SingleInstanceGuard(server_name=name)
    second = SingleInstanceGuard(server_name=name)
    results: list[bool] = []
    try:
        assert first.try_acquire() is True

        def _spawn_second() -> None:
            results.append(second.try_acquire(notify_existing_show=True))

        with qtbot.waitSignal(first.activate_requested, timeout=2000):
            t = threading.Thread(target=_spawn_second)
            t.start()
        t.join(timeout=2.0)
        assert results == [False]
    finally:
        second.release()
        first.release()


def test_tray_controller_actions(qtbot) -> None:
    tray = TrayController(autostart_enabled=True)
    assert tray.autostart_action.isChecked() is True
    tray.set_paused(True)
    assert "Resume" in tray.pause_action.text()
    tray.set_paused(False)
    assert "Pause" in tray.pause_action.text()


def test_end_session_flushes_samples_and_closes_session_as_shutdown(tmp_path: Path) -> None:
    db_path = tmp_path / "bw.db"
    backups_dir = tmp_path / "backups"
    writer = DatabaseWriter(db_path, backups_dir=backups_dir, flush_interval_s=60.0)
    writer.start()
    try:
        sid, _ = writer.start_monitoring_session()
        writer.enqueue_sample(
            sid,
            BatteryReading(
                ts_utc="2026-12-04T11:00:00.000Z",
                tz_offset_min=0,
                mono_ms=1000,
                percent=85,
            ),
        )

        def on_end_session() -> None:
            writer.end_monitoring_session(sid, end_reason=SessionEndReason.SHUTDOWN.value)

        disp = Win32PowerEventDispatcher(on_end_session=on_end_session)
        disp.handle_message(WM_ENDSESSION, 1, 0)
    finally:
        writer.stop()

    repo = BatteryQueryRepository(db_path)
    assert len(repo.get_samples()) == 1
    sessions = repo.get_sessions()
    assert sessions[0]["end_reason"] == SessionEndReason.SHUTDOWN.value
