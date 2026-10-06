"""Adapter vòng đời Qt cho WebSocket server asyncio của extension Google Flow."""

from __future__ import annotations

import asyncio
from concurrent.futures import Future

from PySide6.QtCore import QObject, QThread, Signal

from providers.google_flow.extension_websocket import FlowExtensionWebSocketServer

# Giới hạn trên để app thoát không bao giờ bị treo ở thread WebSocket. Nếu thoát bị treo,
# process cũ vẫn sống và giữ socket của extension, nên instance app sau không bao giờ thấy extension.
STOP_WAIT_MS = 4000
TASK_CANCEL_TIMEOUT = 2.0


class _ExtensionWebSocketWorker(QThread):
    listening_changed = Signal(bool, str)
    client_connection_changed = Signal(bool)
    message_received = Signal(object)
    ping_finished = Signal(bool)

    def __init__(self, host: str, port: int, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.host = host
        self.port = port
        self._loop: asyncio.AbstractEventLoop | None = None
        self._server: FlowExtensionWebSocketServer | None = None
        self._stop_requested = False

    def run(self) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        self._loop = loop
        self._server = FlowExtensionWebSocketServer(self.host, self.port)
        server_task = loop.create_task(
            self._server.serve_forever(
                on_message=self.message_received.emit,
                on_started=lambda: self.listening_changed.emit(True, ""),
                on_connection_changed=self.client_connection_changed.emit,
            )
        )
        server_task.add_done_callback(self._on_server_finished)

        try:
            if not self._stop_requested:
                loop.run_forever()
        finally:
            # Đóng socket trước khi cancel: close handshake bị cancel sẽ để socket còn mở.
            self._server.abort_connections()
            pending = asyncio.all_tasks(loop)
            for task in pending:
                task.cancel()
            if pending:
                loop.run_until_complete(asyncio.wait(pending, timeout=TASK_CANCEL_TIMEOUT))
            loop.close()
            self._server = None
            self._loop = None

    def _on_server_finished(self, task: asyncio.Task[None]) -> None:
        if task.cancelled():
            return
        error = task.exception()
        if error is not None:
            self.listening_changed.emit(False, str(error))
        elif not self._stop_requested:
            self.listening_changed.emit(False, "WebSocket server đã dừng")
        if self._loop is not None:
            self._loop.stop()

    def request_ping(self, timeout: float = 5.0) -> None:
        loop = self._loop
        server = self._server
        if loop is None or server is None or not self.isRunning():
            self.ping_finished.emit(False)
            return

        try:
            future = asyncio.run_coroutine_threadsafe(server.ping(timeout), loop)
        except RuntimeError:
            self.ping_finished.emit(False)
            return
        future.add_done_callback(self._on_ping_finished)

    def auth_snapshot(self) -> dict[str, str]:
        server = self._server
        return server.auth_snapshot() if server is not None else {}

    def request_captcha_token(
        self,
        action: str = "IMAGE_GENERATION",
        timeout: float = 30.0,
    ) -> Future[str]:
        loop = self._loop
        server = self._server
        if loop is None or server is None or not self.isRunning():
            future: Future[str] = Future()
            future.set_exception(ConnectionError("WebSocket server chưa chạy"))
            return future
        try:
            return asyncio.run_coroutine_threadsafe(
                server.request_captcha_token(action, timeout), loop
            )
        except RuntimeError as error:
            future = Future()
            future.set_exception(error)
            return future

    def _on_ping_finished(self, future: Future[bool]) -> None:
        try:
            connected = future.result()
        except Exception:
            connected = False
        self.ping_finished.emit(connected)

    def stop(self) -> None:
        self._stop_requested = True
        if not self.isRunning():
            return
        loop = self._loop
        server = self._server
        if loop is not None and server is not None:
            try:
                # serve_forever() đóng mọi thứ và done-callback của nó sẽ dừng loop.
                loop.call_soon_threadsafe(server.request_stop)
            except RuntimeError:
                pass
        if self.wait(STOP_WAIT_MS):
            return
        if loop is not None:
            try:
                loop.call_soon_threadsafe(loop.stop)
            except RuntimeError:
                pass
        self.wait(STOP_WAIT_MS)


class FlowExtensionWebSocketService(QObject):
    """Cung cấp cho code UI Qt thao tác ping extension không chặn."""

    listening_changed = Signal(bool, str)
    client_connection_changed = Signal(bool)
    message_received = Signal(object)
    ping_finished = Signal(bool)

    def __init__(
        self,
        parent: QObject | None = None,
        host: str = "127.0.0.1",
        port: int = 17773,
    ) -> None:
        super().__init__(parent)
        self._worker = _ExtensionWebSocketWorker(host, port, self)
        self._worker.listening_changed.connect(self.listening_changed)
        self._worker.client_connection_changed.connect(self.client_connection_changed)
        self._worker.message_received.connect(self.message_received)
        self._worker.ping_finished.connect(self.ping_finished)

    def start(self) -> None:
        if not self._worker.isRunning():
            self._worker.start()

    def ping(self, timeout: float = 5.0) -> None:
        self._worker.request_ping(timeout)

    def auth_snapshot(self) -> dict[str, str]:
        return self._worker.auth_snapshot()

    def request_captcha_token(
        self,
        action: str = "IMAGE_GENERATION",
        timeout: float = 30.0,
    ) -> Future[str]:
        """Trả về future; gọi result() từ worker, không gọi trên thread UI Qt."""
        return self._worker.request_captcha_token(action, timeout)

    def stop(self) -> None:
        self._worker.stop()