"""Bridge chuyển được giữa tool YTS Bridge thật và bridge giả lập (chế độ test).

VideoRunner và trang VEO3 chỉ giữ một đối tượng bridge; lớp này chuyển lời gọi tới backend
đang bật và chỉ phát lại signal của backend đó. Chỉ đổi backend khi không có job đang chạy.
"""

from __future__ import annotations

from typing import Any, Callable

from PySide6.QtCore import QObject, Signal

from providers.google_flow.bridge_client import FlowBridgeClient
from providers.google_flow.mock_api_bridge_client import MockFlowApiBridgeClient

BridgeCallback = Callable[[dict[str, Any] | None, str], None]


class SwitchableFlowBridge(QObject):
    state_changed = Signal(str, str)
    page_reset = Signal(str)
    diag = Signal(str)
    # Đã đổi backend: True = chế độ test (mock).
    mode_changed = Signal(bool)

    def __init__(self, real: FlowBridgeClient, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.real = real
        self.mock: MockFlowApiBridgeClient | None = None
        self._active: Any = real
        self._options: dict[str, bool] | None = None
        self._relay(real)

    def _relay(self, backend: QObject) -> None:
        backend.state_changed.connect(lambda state, message, b=backend: self._if_active(b, self.state_changed, state, message))
        backend.page_reset.connect(lambda reason, b=backend: self._if_active(b, self.page_reset, reason))
        backend.diag.connect(lambda message, b=backend: self._if_active(b, self.diag, message))

    def _if_active(self, backend: QObject, signal: Any, *args: Any) -> None:
        if backend is self._active:
            signal.emit(*args)

    @property
    def is_mock(self) -> bool:
        return self._active is not self.real

    def set_mock(self, enabled: bool) -> None:
        """Đổi backend. Người gọi phải bảo đảm VideoRunner không chạy."""
        if enabled == self.is_mock:
            return
        if enabled and self.mock is None:
            self.mock = MockFlowApiBridgeClient(self)
            if self._options is not None:
                self.mock.set_options(**self._options)
            self._relay(self.mock)
        self._active = self.mock if enabled else self.real
        self.diag.emit(f"đổi backend bridge: {'mock (chế độ test)' if enabled else 'YTS Bridge thật'}")
        self.mode_changed.emit(enabled)
        self.state_changed.emit(self.state, self.message)

    # ---------- giao diện giống FlowBridgeClient ----------

    @property
    def state(self) -> str:
        return self._active.state

    @property
    def message(self) -> str:
        return self._active.message

    @property
    def tool_url(self) -> str:
        return self._active.tool_url

    @property
    def is_connected(self) -> bool:
        return self._active.is_connected

    def set_options(self, *, pairing: bool, auto_reconnect: bool) -> None:
        self._options = {"pairing": pairing, "auto_reconnect": auto_reconnect}
        for backend in (self.real, self.mock):
            if backend is not None:
                backend.set_options(**self._options)

    def ensure_ready(self, tool_url: str, callback: Callable[[bool, str], None]) -> None:
        self._active.ensure_ready(tool_url, callback)

    def reconnect(self, reason: str) -> None:
        self._active.reconnect(reason)

    def clear_cache_and_reload(self, callback: Callable[[bool, str], None]) -> None:
        self._active.clear_cache_and_reload(callback)

    def start_video(self, job_id: str, options: dict[str, Any], callback: BridgeCallback) -> None:
        self._active.start_video(job_id, options, callback)

    def list_jobs(self, callback: BridgeCallback) -> None:
        self._active.list_jobs(callback)

    def read_chunk(self, job_id: str, offset: int, length: int, callback: BridgeCallback) -> None:
        self._active.read_chunk(job_id, offset, length, callback)

    def release(self, job_id: str, callback: BridgeCallback) -> None:
        self._active.release(job_id, callback)
