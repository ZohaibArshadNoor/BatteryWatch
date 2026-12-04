"""Single-instance enforcement using a Win32 Named Mutex + QLocalServer wakeup."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
from PySide6 import QtCore, QtNetwork


_ERROR_ALREADY_EXISTS = 183


class SingleInstanceGuard(QtCore.QObject):
    """Ensures only one BatteryWatch instance runs per mutex/server name."""

    activate_requested = QtCore.Signal()

    def __init__(
        self,
        server_name: str = "BatteryWatch_SingleInstance_v1",
        parent: QtCore.QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._server_name = server_name
        self._mutex_handle: int | None = None
        self._server: QtNetwork.QLocalServer | None = None
        self._sockets: list[QtNetwork.QLocalSocket] = []
        self._kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self._kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
        self._kernel32.CreateMutexW.restype = wintypes.HANDLE
        self._kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        self._kernel32.CloseHandle.restype = wintypes.BOOL

    def try_acquire(self, notify_existing_show: bool = True) -> bool:
        """Return True if this process owns the lock; False if another instance is active."""
        mutex_name = f"Local\\{self._server_name}_Mutex"
        ctypes.set_last_error(0)
        handle = self._kernel32.CreateMutexW(None, False, mutex_name)
        err = ctypes.get_last_error()
        if not handle:
            return False

        if err == _ERROR_ALREADY_EXISTS:
            self._kernel32.CloseHandle(handle)
            if notify_existing_show:
                self._signal_existing_instance()
            return False

        self._mutex_handle = int(handle)
        QtNetwork.QLocalServer.removeServer(self._server_name)
        server = QtNetwork.QLocalServer()
        if server.listen(self._server_name):
            server.newConnection.connect(self._on_new_connection)
            self._server = server
        return True

    def _signal_existing_instance(self) -> None:
        probe = QtNetwork.QLocalSocket()
        probe.connectToServer(self._server_name)
        if probe.waitForConnected(300):
            probe.write(b"SHOW\n")
            probe.flush()
            if probe.bytesToWrite() > 0:
                probe.waitForBytesWritten(250)
            probe.waitForDisconnected(200)
        probe.close()

    def _on_new_connection(self) -> None:
        if self._server is None:
            return
        while self._server.hasPendingConnections():
            sock = self._server.nextPendingConnection()
            if sock is None:
                continue
            self._sockets.append(sock)
            buf = bytearray()

            def _consume(s: QtNetwork.QLocalSocket = sock, acc: bytearray = buf) -> None:
                acc.extend(bytes(s.readAll()))
                if b"SHOW" in acc:
                    acc.clear()
                    self.activate_requested.emit()
                    s.close()

            def _cleanup(s: QtNetwork.QLocalSocket = sock) -> None:
                if s in self._sockets:
                    self._sockets.remove(s)

            sock.readyRead.connect(_consume)
            sock.disconnected.connect(_consume)
            sock.disconnected.connect(_cleanup)
            if sock.bytesAvailable() > 0:
                _consume()

    def release(self) -> None:
        for sock in list(self._sockets):
            try:
                sock.close()
            except Exception:
                pass
        self._sockets.clear()
        if self._server is not None:
            self._server.close()
            QtNetwork.QLocalServer.removeServer(self._server_name)
            self._server.deleteLater()
            self._server = None
        if self._mutex_handle is not None:
            try:
                self._kernel32.CloseHandle(self._mutex_handle)
            except Exception:
                pass
            self._mutex_handle = None
