"""Cổng (port) giữa VideoRunner và cơ chế tạo video.

Runner chỉ biết mô hình start → poll → đọc theo đoạn → release; adapter cụ thể được cắm vào từ
composition root (`ui/main_window.py`). GoogleFlowVideoBackend hiện là primary, MockVideoBackend
dùng trong chế độ test, UnavailableBackend là fallback.

Mọi callback kết quả có dạng (result, error): result là dict { ok, code, message, data } hoặc None,
error là chuỗi lỗi kênh truyền (rỗng nếu gọi được). Các signal mà backend phải có:

- state_changed(state, message): trạng thái sẵn sàng hiển thị trên trang VEO3.
- jobs_lost(reason): backend đã mất các job đang tạo (vd. phiên bị tải lại) → runner báo mất kết nối.
- diag(message): dòng kỹ thuật ghi vào file log VEO3.
"""

from __future__ import annotations

from typing import Any, Callable, Protocol

from PySide6.QtCore import QObject, QTimer, Signal

BACKEND_UNAVAILABLE = "unavailable"
BACKEND_LOADING = "loading"
BACKEND_READY = "ready"
BACKEND_ERROR = "error"
BACKEND_NOT_LOGGED_IN = "not_logged_in"

ResultCallback = Callable[[dict[str, Any] | None, str], None]
ReadyCallback = Callable[[bool, str], None]


class VideoBackend(Protocol):
    state: str
    message: str

    @property
    def can_generate(self) -> bool: ...  # noqa: E704

    def ensure_ready(self, callback: ReadyCallback) -> None: ...  # noqa: E704
    def start_video(self, job_id: str, options: dict[str, Any], callback: ResultCallback) -> None: ...  # noqa: E704
    def list_jobs(self, callback: ResultCallback) -> None: ...  # noqa: E704
    def read_chunk(self, job_id: str, offset: int, length: int, callback: ResultCallback) -> None: ...  # noqa: E704
    def release(self, job_id: str, callback: ResultCallback) -> None: ...  # noqa: E704


UNAVAILABLE_MESSAGE = "Chưa cấu hình backend tạo video."


class UnavailableBackend(QObject):
    """Backend tạm khi chưa có cơ chế tạo video: không gửi gì, mọi lệnh đều báo chưa hỗ trợ."""

    state_changed = Signal(str, str)
    jobs_lost = Signal(str)
    diag = Signal(str)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.state = BACKEND_UNAVAILABLE
        self.message = UNAVAILABLE_MESSAGE

    @property
    def can_generate(self) -> bool:
        return False

    def ensure_ready(self, callback: ReadyCallback) -> None:
        QTimer.singleShot(0, lambda: callback(False, self.message))

    def start_video(self, job_id: str, options: dict[str, Any], callback: ResultCallback) -> None:
        self._refuse(callback)

    def list_jobs(self, callback: ResultCallback) -> None:
        self._refuse(callback)

    def read_chunk(self, job_id: str, offset: int, length: int, callback: ResultCallback) -> None:
        self._refuse(callback)

    def release(self, job_id: str, callback: ResultCallback) -> None:
        self._refuse(callback)

    def _refuse(self, callback: ResultCallback) -> None:
        QTimer.singleShot(0, lambda: callback(None, self.message))
