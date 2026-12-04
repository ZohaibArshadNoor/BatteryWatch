"""System tray icon controller and Win32 native event filter."""

from __future__ import annotations

from PySide6 import QtCore, QtGui, QtWidgets

from app.core.enums import APP_NAME
from app.monitoring.power_events import Win32PowerEventDispatcher


def create_tray_icon_image() -> QtGui.QIcon:
    """Create a crisp programmatic battery icon so no external .ico asset can go missing."""
    pm = QtGui.QPixmap(64, 64)
    pm.fill(QtCore.Qt.GlobalColor.transparent)
    painter = QtGui.QPainter(pm)
    painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)

    # Outer battery body
    painter.setPen(QtGui.QPen(QtGui.QColor("#e2e8f0"), 4))
    painter.setBrush(QtGui.QBrush(QtGui.QColor("#1e293b")))
    painter.drawRoundedRect(10, 14, 40, 42, 6, 6)
    # Battery terminal cap
    painter.setBrush(QtGui.QBrush(QtGui.QColor("#e2e8f0")))
    painter.drawRect(22, 6, 16, 8)
    # Charge level bar
    painter.setPen(QtCore.Qt.PenStyle.NoPen)
    painter.setBrush(QtGui.QBrush(QtGui.QColor("#22c55e")))
    painter.drawRoundedRect(16, 26, 28, 24, 3, 3)
    painter.end()
    return QtGui.QIcon(pm)


class TrayController(QtWidgets.QSystemTrayIcon):
    """System tray icon with Open, Pause/Resume, Start with Windows, Export, Backup, and Exit."""

    open_dashboard_requested = QtCore.Signal()
    pause_resume_requested = QtCore.Signal()
    export_requested = QtCore.Signal()
    backup_requested = QtCore.Signal()
    autostart_toggled = QtCore.Signal(bool)
    exit_requested = QtCore.Signal()

    def __init__(
        self,
        autostart_enabled: bool = True,
        parent: QtCore.QObject | None = None,
    ) -> None:
        super().__init__(create_tray_icon_image(), parent)
        self.setToolTip(APP_NAME)

        menu = QtWidgets.QMenu()
        self.open_action = menu.addAction("Open Dashboard")
        self.open_action.triggered.connect(self.open_dashboard_requested.emit)

        self.pause_action = menu.addAction("Pause Monitoring")
        self.pause_action.triggered.connect(self.pause_resume_requested.emit)

        self.autostart_action = menu.addAction("Start with Windows")
        self.autostart_action.setCheckable(True)
        self.autostart_action.setChecked(autostart_enabled)
        self.autostart_action.toggled.connect(self.autostart_toggled.emit)

        menu.addSeparator()
        self.export_action = menu.addAction("Export (Excel / CSV)")
        self.export_action.triggered.connect(self.export_requested.emit)

        self.backup_action = menu.addAction("Backup Database")
        self.backup_action.triggered.connect(self.backup_requested.emit)

        menu.addSeparator()
        self.exit_action = menu.addAction("Exit")
        self.exit_action.triggered.connect(self.exit_requested.emit)

        self.setContextMenu(menu)
        self.activated.connect(self._on_activated)

    def _on_activated(self, reason: QtWidgets.QSystemTrayIcon.ActivationReason) -> None:
        if reason in (
            QtWidgets.QSystemTrayIcon.ActivationReason.Trigger,
            QtWidgets.QSystemTrayIcon.ActivationReason.DoubleClick,
        ):
            self.open_dashboard_requested.emit()

    def set_paused(self, paused: bool) -> None:
        self.pause_action.setText("Resume Monitoring" if paused else "Pause Monitoring")

    def set_autostart_checked(self, enabled: bool) -> None:
        blocked = self.autostart_action.blockSignals(True)
        self.autostart_action.setChecked(enabled)
        self.autostart_action.blockSignals(blocked)


class WindowsNativeEventFilter(QtCore.QAbstractNativeEventFilter):
    """Forwards Win32 WM_POWERBROADCAST and WM_ENDSESSION messages to Win32PowerEventDispatcher."""

    def __init__(self, dispatcher: Win32PowerEventDispatcher) -> None:
        super().__init__()
        self._dispatcher = dispatcher

    def nativeEventFilter(self, eventType, message):  # noqa: N802
        if eventType in (b"windows_generic_MSG", b"windows_dispatcher_MSG"):
            try:
                import ctypes
                from ctypes import wintypes

                msg = wintypes.MSG.from_address(int(message))
                self._dispatcher.handle_message(int(msg.message), int(msg.wParam), int(msg.lParam))
            except Exception:
                pass
        return False, 0
