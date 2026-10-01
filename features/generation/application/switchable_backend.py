"""Backend chuyển được giữa cơ chế tạo video chính và backend giả lập (chế độ test).

VideoRunner và trang VEO3 chỉ giữ một đối tượng backend; lớp này chuyển lời gọi tới backend đang bật
và chỉ phát lại signal của backend đó. Backend giả lập do composition root truyền vào qua `mock_factory`
(tạo khi bật lần đầu), nên luồng chính không import code test. Chỉ đổi backend khi runner không chạy.
"""

from __future__ import annotations

from typing import Any, Callable

from PySide6.QtCore import QObject, Signal

from features.generation.application.video_backend import ReadyCallback, ResultCallback


class SwitchableVideoBackend(QObject):
    state_changed = Signal(str, str)
    jobs_lost = Signal(str)
    diag = Signal(str)
    # Đã đổi backend: True = chế độ test (mock).
    mode_changed = Signal(bool)

    def __init__(
        self,
        primary: QObject,
        mock_factory: Callable[[QObject], QObject] | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self.primary = primary
        self._mock_factory = mock_factory
        self.mock: Any = None
        self._active: Any = primary
        self._relay(primary)

    def _relay(self, backend: QObject) -> None:
        backend.state_changed.connect(lambda state, message, b=backend: self._if_active(b, self.state_changed, state, message))
        backend.jobs_lost.connect(lambda reason, b=backend: self._if_active(b, self.jobs_lost, reason))
        backend.diag.connect(lambda message, b=backend: self._if_active(b, self.diag, message))

    def _if_active(self, backend: QObject, signal: Any, *args: Any) -> None:
        if backend is self._active:
            signal.emit(*args)

    @property
    def supports_mock(self) -> bool:
        return self._mock_factory is not None

    @property
    def is_mock(self) -> bool:
        return self._active is not self.primary

    def set_mock(self, enabled: bool) -> None:
        """Đổi backend. Người gọi phải bảo đảm VideoRunner không chạy."""
        if enabled == self.is_mock or (enabled and self._mock_factory is None):
            return
        if enabled and self.mock is None:
            self.mock = self._mock_factory(self)
            self._relay(self.mock)
        self._active = self.mock if enabled else self.primary
        self.diag.emit(f"đổi backend: {'giả lập (chế độ test)' if enabled else 'cơ chế chính'}")
        self.mode_changed.emit(enabled)
        self.state_changed.emit(self.state, self.message)

    # ---------- giao diện VideoBackend ----------

    @property
    def state(self) -> str:
        return self._active.state

    @property
    def message(self) -> str:
        return self._active.message

    @property
    def can_generate(self) -> bool:
        return bool(self._active.can_generate)

    def ensure_ready(self, callback: ReadyCallback) -> None:
        self._active.ensure_ready(callback)

    def reconnect(self, reason: str) -> None:
        reconnect = getattr(self._active, "reconnect", None)
        if reconnect is not None:
            reconnect(reason)

    def start_video(self, job_id: str, options: dict[str, Any], callback: ResultCallback) -> None:
        self._active.start_video(job_id, options, callback)

    def list_jobs(self, callback: ResultCallback) -> None:
        self._active.list_jobs(callback)

    def read_chunk(self, job_id: str, offset: int, length: int, callback: ResultCallback) -> None:
        self._active.read_chunk(job_id, offset, length, callback)

    def release(self, job_id: str, callback: ResultCallback) -> None:
        self._active.release(job_id, callback)
