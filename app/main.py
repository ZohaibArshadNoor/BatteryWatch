"""Main application entry point and controller wiring for BatteryWatch."""

from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
import json
import logging
from pathlib import Path
import sys
import threading
import time
from typing import Any

from PySide6 import QtCore, QtWidgets

from app.analytics.summary import compute_dashboard_summary
from app.anomaly_detection.detector import BatteryEventDetector
from app.anomaly_detection.session_tracker import ClosedSessionRecord, PowerSessionTracker
from app.battery.interface import BatteryReader
from app.battery.powercfg_importer import PowerCfgImporter
from app.battery.windows_reader import WindowsBatteryReader
from app.config.settings import AppConfig
from app.core.enums import APP_NAME, APP_VERSION, EventType, GapCause, MonitoringState, SessionEndReason
from app.core.models import BatteryAnomaly, BatteryEvent, BatteryReading, MonitoringGap, utc_now_iso
from app.database.queries import BatteryQueryRepository
from app.database.writer import DatabaseWriter
from app.monitoring.monitor import BatteryMonitor
from app.monitoring.power_events import Win32PowerEventDispatcher
from app.notifications.notifier import AnomalyNotifier
from app.services.single_instance import SingleInstanceGuard
from app.services.startup import WindowsStartupManager
from app.services.tray import TrayController, WindowsNativeEventFilter
from app.ui.export_dialog import ExportDialog
from app.ui.main_window import MainWindow
from app.utils.logging_setup import configure_logging, install_global_exception_hooks


def _parse_iso_utc(ts_utc: str) -> datetime:
    iso = ts_utc[:-1] + "+00:00" if ts_utc.endswith("Z") else ts_utc
    return datetime.fromisoformat(iso)


def _sample_row_to_reading(row: dict[str, Any]) -> BatteryReading:
    """Reconstruct a BatteryReading from a persisted battery_samples row for cross-restart continuity."""
    def _opt_bool(val: Any) -> bool | None:
        return None if val is None else bool(val)

    return BatteryReading(
        ts_utc=str(row["ts_utc"]),
        tz_offset_min=int(row["tz_offset_min"]),
        # Reset mono_ms to 0 so elapsed_s across reboots falls back to wall-clock UTC difference.
        mono_ms=0,
        percent=row.get("percent"),
        percent_source=row.get("percent_source"),
        ac_online=_opt_bool(row.get("ac_online")),
        charging=_opt_bool(row.get("charging")),
        discharging=_opt_bool(row.get("discharging")),
        remaining_mwh=row.get("remaining_mwh"),
        full_charge_mwh=row.get("full_charge_mwh"),
        design_mwh=row.get("design_mwh"),
        derived_percent=row.get("derived_percent"),
        voltage_mv=row.get("voltage_mv"),
        rate_mw=row.get("rate_mw"),
        current_ma_derived=row.get("current_ma_derived"),
        est_runtime_sec=row.get("est_runtime_sec"),
    )


class BatteryWatchController(QtCore.QObject):
    """Coordinates monitoring engine, detector, SQLite writer, tray, notifications, and UI."""

    anomaly_ready_for_notify = QtCore.Signal(object, int)
    sample_received = QtCore.Signal()

    def __init__(
        self,
        config: AppConfig,
        reader: BatteryReader | None = None,
        startup_manager: WindowsStartupManager | None = None,
        single_instance_name: str = "BatteryWatch_SingleInstance_v1",
        minimized: bool = False,
        autostart: bool = False,
        enable_powercfg_import: bool = True,
        parent: QtCore.QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self.config = config
        self.config.ensure_directories()
        self._minimized = minimized
        self._autostart = autostart
        self._enable_powercfg = enable_powercfg_import

        self.single_instance = SingleInstanceGuard(server_name=single_instance_name, parent=self)
        self._owns_instance = False

        self.logger, self._log_handler, self._db_log_handler = configure_logging(self.config.logs_dir)
        self.writer = DatabaseWriter(
            db_path=self.config.db_path,
            backups_dir=self.config.backups_dir,
            flush_interval_s=self.config.sample_flush_interval_s,
            max_backups=self.config.max_backups,
            max_buffer_samples=self.config.max_write_buffer_samples,
            backup_interval_s=self.config.backup_interval_hours * 3600.0,
            on_log=self._on_internal_log,
        )
        self.repo = BatteryQueryRepository(self.config.db_path)
        self.reader: BatteryReader = reader or WindowsBatteryReader(
            enable_wmi_fallback=self.config.enable_wmi_fallback
        )
        self.detector = BatteryEventDetector(
            fcc_change_threshold_pct=self.config.fcc_change_threshold_pct,
            remaining_change_threshold_pct=self.config.remaining_change_threshold_pct,
        )
        self.session_tracker = PowerSessionTracker()
        self.startup_manager = startup_manager or WindowsStartupManager()

        self.tray: TrayController | None = None
        self.notifier = AnomalyNotifier(logger=self.logger)
        self.main_window: MainWindow | None = None
        self.monitor: BatteryMonitor | None = None
        self._native_filter: WindowsNativeEventFilter | None = None

        self._session_id: int | None = None
        self._last_reading: BatteryReading | None = None
        self._pending_startup_after_gap: bool = False
        self._startup_gap_s: float | None = None
        self._pipeline_lock = threading.Lock()
        self._shutting_down = False
        self._prev_excepthooks: tuple[Any, Any] | None = None

        self.anomaly_ready_for_notify.connect(self._notify_anomaly_on_ui_thread)

    def _on_internal_log(self, level: str, module: str, message: str) -> None:
        lvl = getattr(logging, level.upper(), logging.INFO)
        logging.getLogger(f"batterywatch.{module}").log(lvl, message)

    def start(self, qt_app: QtWidgets.QApplication) -> bool:
        """Acquire single-instance lock, initialize DB/monitoring/UI, and return False if duplicate."""
        self._owns_instance = self.single_instance.try_acquire(notify_existing_show=not self._autostart)
        if not self._owns_instance:
            return False

        startup_diag = self.writer.start()
        self.logger, self._log_handler, self._db_log_handler = configure_logging(
            self.config.logs_dir,
            db_write_log_fn=self.writer.write_log,
        )
        self._prev_excepthooks = install_global_exception_hooks(self.logger)

        if startup_diag.user_notice:
            self.logger.warning(startup_diag.user_notice)

        self._session_id, crash_gap = self.writer.start_monitoring_session(app_version=APP_VERSION)
        self.logger.info(
            "BatteryWatch %s started (session_id=%s, minimized=%s, autostart=%s)",
            APP_VERSION,
            self._session_id,
            self._minimized,
            self._autostart,
        )
        if crash_gap is not None:
            self.logger.warning(
                "Previous session did not exit cleanly; recorded crash gap of %.1fs",
                crash_gap.duration_s,
            )

        # Seed detector from last valid sample before restart so Event History & cross-restart drops persist
        prev_sample = self.repo.get_latest_valid_sample()
        if prev_sample is not None:
            self.detector.seed_previous(_sample_row_to_reading(prev_sample))
            self._pending_startup_after_gap = True
            now_utc, _ = utc_now_iso()
            try:
                gap_s = round(
                    max(0.0, (_parse_iso_utc(now_utc) - _parse_iso_utc(str(prev_sample["ts_utc"]))).total_seconds()),
                    3,
                )
            except Exception:
                gap_s = None
            self._startup_gap_s = gap_s
            if crash_gap is None and gap_s is not None and gap_s > self.config.gap_threshold_s:
                prev_sess = self.repo.get_previous_closed_session(self._session_id)
                prev_reason = str(prev_sess.get("end_reason") or "") if prev_sess else ""
                gap_cause = (
                    GapCause.SHUTDOWN.value
                    if prev_reason == SessionEndReason.SHUTDOWN.value
                    else GapCause.UNKNOWN.value
                )
                self.writer.write_gap(
                    self._session_id,
                    MonitoringGap(
                        gap_start_utc=str(prev_sample["ts_utc"]),
                        gap_end_utc=now_utc,
                        duration_s=gap_s,
                        cause=gap_cause,
                    ),
                )

        # Settings & Startup registration
        setting_autostart = self.repo.get_setting("autostart_enabled", "1") == "1"
        first_run_notified = self.repo.get_setting("first_run_notified", "0") == "1"
        dark_theme = self.repo.get_setting("dark_theme", "1") == "1"

        is_first_run = not first_run_notified
        startup_status, created_or_repaired = self.startup_manager.sync_on_launch(
            setting_enabled=setting_autostart,
            is_first_run=is_first_run,
        )
        effective_autostart = startup_status.effective_enabled
        if startup_status.owner_disabled and setting_autostart:
            self.writer.upsert_setting("autostart_enabled", "0")

        # Tray + Notifier
        qt_app.setQuitOnLastWindowClosed(False)
        self.tray = TrayController(autostart_enabled=effective_autostart, parent=self)
        self.notifier.set_sender(self._tray_send_message)

        # Main Window
        self.main_window = MainWindow(
            refresh_callback=self._build_dashboard_payload,
            dark_theme=dark_theme,
            autostart_enabled=effective_autostart,
            hide_on_close=True,
        )
        if startup_diag.user_notice:
            self.main_window.set_notice(startup_diag.user_notice)

        # Wire UI & Tray actions
        self.single_instance.activate_requested.connect(self.show_dashboard)
        self.tray.open_dashboard_requested.connect(self.show_dashboard)
        self.tray.pause_resume_requested.connect(self._toggle_pause_from_tray)
        self.tray.export_requested.connect(self._open_export_dialog)
        self.tray.backup_requested.connect(self._trigger_manual_backup)
        self.tray.autostart_toggled.connect(self._set_autostart_enabled)
        self.tray.exit_requested.connect(lambda: self.shutdown(qt_app, SessionEndReason.CLEAN_EXIT.value))

        self.main_window.pause_toggled.connect(self._set_paused)
        self.main_window.export_requested.connect(self._open_export_dialog)
        self.main_window.backup_requested.connect(self._trigger_manual_backup)
        self.main_window.theme_toggled.connect(lambda dark: self.writer.upsert_setting("dark_theme", "1" if dark else "0"))
        self.main_window.autostart_toggled.connect(self._set_autostart_enabled)
        self.main_window.exit_requested.connect(lambda: self.shutdown(qt_app, SessionEndReason.CLEAN_EXIT.value))

        # Monitoring Engine
        self.monitor = BatteryMonitor(
            reader=self.reader,
            poll_interval_s=self.config.poll_interval_s,
            gap_threshold_s=self.config.gap_threshold_s,
            startup_retry_max_attempts=self.config.startup_retry_max_attempts,
            startup_retry_base_delay_s=self.config.startup_retry_base_delay_s,
            on_sample=self._on_monitor_sample,
            on_gap=self._on_monitor_gap,
            on_power_event=self._on_power_event,
            on_log=self._on_internal_log,
        )

        # Win32 native suspend / resume / shutdown hook
        dispatcher = Win32PowerEventDispatcher(
            on_suspend=self.monitor.notify_suspend,
            on_resume=self.monitor.notify_resume,
            on_end_session=lambda: self.shutdown(qt_app, SessionEndReason.SHUTDOWN.value),
        )
        self._native_filter = WindowsNativeEventFilter(dispatcher)
        qt_app.installNativeEventFilter(self._native_filter)

        # Start monitoring immediately before showing tray/window
        self.monitor.start()
        self.tray.show()
        self.main_window.start_auto_refresh()

        if is_first_run:
            self.writer.upsert_setting("first_run_notified", "1")
            if effective_autostart or created_or_repaired:
                self.notifier.notify_info(
                    "BatteryWatch Started",
                    "BatteryWatch is running in the tray and will start automatically with Windows. "
                    "You can turn this off in the tray menu or dashboard.",
                )

        if self._enable_powercfg and self.config.import_powercfg_on_start:
            threading.Thread(
                target=self._import_powercfg_background,
                name="BatteryWatchPowerCfgThread",
                daemon=True,
            ).start()

        if not self._minimized and not self._autostart:
            self.show_dashboard()

        return True

    def _tray_send_message(self, title: str, body: str) -> None:
        if self.tray is None:
            raise RuntimeError("Tray icon is not initialized")
        if QtWidgets.QApplication.instance() is not None and not QtWidgets.QSystemTrayIcon.isSystemTrayAvailable():
            raise RuntimeError("System tray is unavailable")
        icon = (
            QtWidgets.QSystemTrayIcon.MessageIcon.Warning
            if "ANOMALY" in title.upper()
            else QtWidgets.QSystemTrayIcon.MessageIcon.Information
        )
        self.tray.showMessage(title, body, icon, 8000)

    @QtCore.Slot(object, int)
    def _notify_anomaly_on_ui_thread(self, anomaly: BatteryAnomaly, tz_offset_min: int) -> None:
        self.notifier.notify_anomaly(anomaly, tz_offset_min=tz_offset_min)

    def _import_powercfg_background(self) -> None:
        report = PowerCfgImporter().import_report()
        if report.error:
            self.logger.warning("powercfg session-start import failed: %s", report.error)
            return
        self.writer.write_powercfg_report(report)
        self.logger.info(
            "Imported powercfg battery report (%d daily history entries)",
            len(report.history),
        )

    def _persist_closed_power_session(self, closed: ClosedSessionRecord) -> None:
        if closed.db_id is None:
            return
        if closed.kind == "charging":
            self.writer.close_charging_session(
                closed.db_id,
                closed.end_utc,
                closed.end_percent,
                closed.duration_s,
                closed.end_reason,
            )
        elif closed.kind == "discharging":
            self.writer.close_discharging_session(
                closed.db_id,
                closed.end_utc,
                closed.end_percent,
                closed.duration_s,
                closed.observed_rate_pct_per_hour,
                closed.end_reason,
            )

    def _on_monitor_sample(
        self,
        reading: BatteryReading,
        after_gap: bool,
        gap: MonitoringGap | None,
    ) -> None:
        with self._pipeline_lock:
            if self._session_id is None:
                return
            sid = self._session_id
            self._last_reading = reading
            effective_after_gap = after_gap
            gap_dur = gap.duration_s if gap is not None else None
            if self._pending_startup_after_gap and reading.is_valid_percent:
                effective_after_gap = True
                if gap_dur is None:
                    gap_dur = self._startup_gap_s
                self._pending_startup_after_gap = False
                self._startup_gap_s = None
            det = self.detector.process(reading, after_gap=effective_after_gap, gap_duration_s=gap_dur)

            # Persist charging/discharging session transitions
            closed, opened = self.session_tracker.process(reading, after_gap=effective_after_gap)
            if closed is not None:
                self._persist_closed_power_session(closed)
            if opened is not None:
                if opened.kind == "charging":
                    db_id = self.writer.open_charging_session(
                        sid, opened.start_utc, opened.start_percent, opened.ac_info
                    )
                else:
                    db_id = self.writer.open_discharging_session(
                        sid, opened.start_utc, opened.start_percent
                    )
                self.session_tracker.set_active_db_id(db_id)

            if det.events:
                # Commit sample + events + anomaly to DB BEFORE notifying user.
                for idx, ev in enumerate(det.events):
                    sample_arg = reading if idx == 0 else None
                    anom_arg = (
                        det.anomaly
                        if ev.event_type in (EventType.ABNORMAL_DECREASE.value, EventType.ABNORMAL_INCREASE.value)
                        else None
                    )
                    self.writer.write_event_and_anomaly(sid, sample_arg, ev, anom_arg)
                if det.anomaly is not None:
                    self.anomaly_ready_for_notify.emit(det.anomaly, reading.tz_offset_min)
            else:
                self.writer.enqueue_sample(sid, reading)

        self.sample_received.emit()

    def _on_monitor_gap(self, gap: MonitoringGap) -> None:
        if self._session_id is not None:
            self.writer.write_gap(self._session_id, gap)

    def _on_power_event(self, event_type: str, ts_utc: str, tz_offset_min: int, detail: dict[str, Any]) -> None:
        if self._session_id is not None:
            ev = BatteryEvent(
                ts_utc=ts_utc,
                tz_offset_min=tz_offset_min,
                event_type=event_type,
                detail_json=json.dumps(detail, separators=(",", ":")),
            )
            self.writer.write_event_and_anomaly(self._session_id, None, ev, None)

    def _build_dashboard_payload(self, range_seconds: int | None) -> dict[str, Any]:
        start_utc: str | None = None
        if range_seconds is not None:
            cutoff = datetime.now(timezone.utc) - timedelta(seconds=int(range_seconds))
            start_utc = cutoff.strftime("%Y-%m-%dT%H:%M:%S.000Z")

        samples = self.repo.get_samples(start_utc=start_utc)
        events = self.repo.get_events(start_utc=start_utc)
        anomalies = self.repo.get_anomalies(start_utc=start_utc)
        charging = self.repo.get_charging_sessions(start_utc=start_utc)
        discharging = self.repo.get_discharging_sessions(start_utc=start_utc)
        gaps = self.repo.get_gaps(start_utc=start_utc)
        all_events = self.repo.get_events() if start_utc is not None else events
        all_anomalies = self.repo.get_anomalies() if start_utc is not None else anomalies
        all_gaps = self.repo.get_gaps() if start_utc is not None else gaps
        sessions = self.repo.get_sessions() if start_utc is None else None
        latest = self.repo.get_latest_sample()
        logs = self.repo.get_logs(limit=100)

        summary = compute_dashboard_summary(
            samples=samples,
            events=events,
            anomalies=anomalies,
            charging_sessions=charging,
            discharging_sessions=discharging,
            sessions=sessions,
        )
        return {
            "latest_sample": latest,
            "monitoring_state": self.monitor.state if self.monitor else MonitoringState.STOPPED,
            "summary": summary,
            "samples": samples,
            "events": events,
            "anomalies": anomalies,
            "charging_sessions": charging,
            "discharging_sessions": discharging,
            "gaps": gaps,
            "all_events": all_events,
            "all_anomalies": all_anomalies,
            "all_gaps": all_gaps,
            "logs": logs,
        }

    def show_dashboard(self) -> None:
        if self.main_window is not None:
            self.main_window.show()
            self.main_window.raise_()
            self.main_window.activateWindow()

    def _set_paused(self, paused: bool) -> None:
        if self.monitor is not None:
            if paused:
                self.monitor.pause()
            else:
                self.monitor.resume()
        if self.tray is not None:
            self.tray.set_paused(paused)
        if self.main_window is not None:
            self.main_window.set_paused_state(paused)

    def _toggle_pause_from_tray(self) -> None:
        if self.monitor is not None:
            self._set_paused(not self.monitor.is_paused)

    def _set_autostart_enabled(self, enabled: bool) -> None:
        if enabled:
            self.startup_manager.enable()
        else:
            self.startup_manager.disable()
        self.writer.upsert_setting("autostart_enabled", "1" if enabled else "0")
        if self.tray is not None:
            self.tray.set_autostart_checked(enabled)
        if self.main_window is not None:
            self.main_window.set_autostart_checked(enabled)

    def _trigger_manual_backup(self) -> None:
        try:
            path = self.writer.create_manual_backup()
            if path and self.main_window is not None and self.main_window.isVisible():
                QtWidgets.QMessageBox.information(self.main_window, "Backup Created", f"Database backed up to:\n{path}")
        except Exception as exc:
            self.logger.error("Manual backup failed: %s", exc)

    def _open_export_dialog(self) -> None:
        self.show_dashboard()
        dlg = ExportDialog(self.config.db_path, self.config.exports_dir, parent=self.main_window)
        dlg.exec()

    def shutdown(
        self,
        qt_app: QtWidgets.QApplication | None = None,
        end_reason: str = SessionEndReason.CLEAN_EXIT.value,
    ) -> None:
        if self._shutting_down:
            return
        self._shutting_down = True
        self.logger.info("BatteryWatch shutting down (reason=%s)", end_reason)

        if self.main_window is not None:
            self.main_window.stop_auto_refresh()
            self.main_window.set_force_quit(True)
            self.main_window.close()

        if self.monitor is not None:
            self.monitor.stop()

        with self._pipeline_lock:
            end_utc, _ = utc_now_iso()
            end_mono = self._last_reading.mono_ms if self._last_reading else int(time.monotonic() * 1000)
            end_pct = self._last_reading.percent if self._last_reading else None
            closed = self.session_tracker.force_close(end_utc, end_mono, end_pct, end_reason)
            if closed is not None:
                self._persist_closed_power_session(closed)

        if self._session_id is not None:
            try:
                self.writer.end_monitoring_session(self._session_id, end_reason=end_reason)
            except Exception as exc:
                self.logger.error("Failed to close session cleanly: %s", exc)

        self.writer.stop()
        if self.tray is not None:
            self.tray.hide()
        if self._native_filter is not None and qt_app is not None:
            try:
                qt_app.removeNativeEventFilter(self._native_filter)
            except Exception:
                pass
        self.single_instance.release()
        if self._prev_excepthooks is not None:
            sys.excepthook, threading.excepthook = self._prev_excepthooks

        if qt_app is not None:
            qt_app.quit()


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="BatteryWatch Windows Battery Monitor")
    parser.add_argument("--minimized", action="store_true", help="Start minimized to the system tray")
    parser.add_argument("--autostart", action="store_true", help="Launched automatically at Windows sign-in")
    parser.add_argument("--remove-startup", action="store_true", help="Remove Windows startup registration and exit")
    parser.add_argument("--install-startup", action="store_true", help="Register Windows startup entry and exit")
    parser.add_argument("--data-dir", type=Path, default=None, help="Override base directory for data/logs/exports")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)

    if args.remove_startup:
        removed = WindowsStartupManager().disable()
        print("Removed BatteryWatch startup entry." if removed else "No BatteryWatch startup entry found.")
        return 0

    if args.install_startup:
        cmd = WindowsStartupManager().enable()
        print(f"Registered BatteryWatch startup entry: {cmd}")
        return 0

    config = AppConfig.from_base_dir(base_dir=args.data_dir)
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setApplicationVersion(APP_VERSION)

    controller = BatteryWatchController(
        config=config,
        minimized=bool(args.minimized or args.autostart),
        autostart=bool(args.autostart),
    )
    if not controller.start(app):
        return 0

    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
