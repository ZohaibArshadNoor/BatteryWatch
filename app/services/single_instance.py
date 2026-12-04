"""Single-instance enforcement using QLocalServer / QLocalSocket."""

from __future__ import annotations

from PySide6 import QtCore, QtNetwork


class SingleInstanceGuard(QtCore.QObject):
    """Ensures only one BatteryWatch instance runs per server name."""

    activate_requested = QtCore.Signal()

    def __init__(
        self,
        server_name: str = "BatteryWatch_SingleInstance_v1",
        parent: QtCore.QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._server_name = server_name
        self._server: QtNetwork.QLocalServer | None = None
        self._sockets: list[QtNetwork.QLocalSocket] = []

    def try_acquire(self, notify_existing_show: bool = True) -> bool:
        """Return True if this process owns the lock; False if another instance is active."""
        probe = QtNetwork.QLocalSocket()
        probe.connectToServer(self._server_name)
        if probe.waitForConnected(250):
            if notify_existing_show:
                probe.write(b"SHOW\n")
                probe.flush()
                if probe.bytesToWrite() > 0:
                    probe.waitForBytesWritten(250)
                probe.waitForDisconnected(200)
            probe.close()
            return False

        # Clean up any stale socket left by an ungraceful crash before listening.
        QtNetwork.QLocalServer.removeServer(self._server_name)
        server = QtNetwork.QLocalServer(self)
        if not server.listen(self._server_name):
            return False
        server.newConnection.connect(self._on_new_connection)
        self._server = server
        return True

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
                s.deleteLater()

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
            self._server = None
