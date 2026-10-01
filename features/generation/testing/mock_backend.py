"""Backend giả lập để test luồng phía app của trang VEO3, không gọi dịch vụ ngoài nào.

Cùng giao diện VideoBackend (application/video_backend.py): nhận job, sau một khoảng ngắn trả về một
file MP4 giả mà mp4_probe chấp nhận, cho phép đọc theo đoạn và release. Nhờ vậy VideoRunner chạy thật
toàn bộ hàng đợi, poll, tải về, ghi file/CSV và recovery.

Bật từ trang VEO3: "Tùy chọn" → "Chế độ test". Không nằm trong luồng chính: composition root chỉ truyền
factory vào SwitchableVideoBackend, backend này được tạo khi bật lần đầu.

Tùy chỉnh:

    YTS_MOCK_GENERATION_MS=1200   thời gian "tạo" mỗi video (0–60000 ms)
"""

from __future__ import annotations

import base64
import os
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from PySide6.QtCore import QObject, QTimer, Signal

from features.generation.application.video_backend import BACKEND_READY, ResultCallback


def _env_int(name: str, default: int, *, low: int, high: int) -> int:
    try:
        value = int(os.getenv(name, ""))
    except ValueError:
        return default
    return max(low, min(high, value))


def _box(kind: bytes, payload: bytes) -> bytes:
    return (len(payload) + 8).to_bytes(4, "big") + kind + payload


def _mock_mp4(width: int = 1280, height: int = 720, duration_ms: int = 4011) -> bytes:
    """Payload giống MP4 rất nhỏ, đủ để mp4_probe đọc được kích thước/thời lượng (không phát được)."""
    ftyp = _box(b"ftyp", b"isom" + (0).to_bytes(4, "big") + b"isomiso2mp41")
    mvhd = _box(
        b"mvhd",
        b"\x00\x00\x00\x00"
        + (0).to_bytes(4, "big")
        + (0).to_bytes(4, "big")
        + (1000).to_bytes(4, "big")
        + int(duration_ms).to_bytes(4, "big")
        + b"\x00\x01\x00\x00"
        + b"\x01\x00\x00\x00"
        + b"\x00" * 72,
    )
    tkhd = _box(
        b"tkhd",
        b"\x00\x00\x00\x07"
        + b"\x00" * 76
        + (int(width) << 16).to_bytes(4, "big")
        + (int(height) << 16).to_bytes(4, "big"),
    )
    hdlr = _box(
        b"hdlr",
        b"\x00\x00\x00\x00"
        + b"\x00\x00\x00\x00"
        + b"vide"
        + b"\x00" * 12
        + b"MockVideo\x00",
    )
    mdia = _box(b"mdia", hdlr)
    trak = _box(b"trak", tkhd + mdia)
    moov = _box(b"moov", mvhd + trak)
    mdat = _box(b"mdat", b"mock-video-payload\x00")
    return ftyp + moov + mdat


@dataclass
class _MockJob:
    job_id: str
    options: dict[str, Any]
    status: str = "running"
    started_at: int = field(default_factory=lambda: int(time.time() * 1000))
    finished_at: int = 0
    media_id: str = ""
    mime_type: str = "video/mp4"
    b64: str = ""
    error: dict[str, str] | None = None

    def item(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "jobId": self.job_id,
            "kind": "video",
            "status": self.status,
            "startedAt": self.started_at,
        }
        if self.finished_at:
            out["finishedAt"] = self.finished_at
        if self.media_id:
            out["mediaId"] = self.media_id
        if self.mime_type:
            out["mimeType"] = self.mime_type
        if self.b64:
            out["base64Length"] = len(self.b64)
        if self.error:
            out["error"] = self.error
        return out


class MockVideoBackend(QObject):
    """Backend giả lập trong process: luôn sẵn sàng, mọi video đều thành công."""

    state_changed = Signal(str, str)
    jobs_lost = Signal(str)
    diag = Signal(str)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.state = BACKEND_READY
        self.message = "Backend giả lập sẵn sàng (không gọi dịch vụ ngoài)"
        self._jobs: dict[str, _MockJob] = {}
        self._generation_ms = _env_int("YTS_MOCK_GENERATION_MS", 1200, low=0, high=60_000)
        QTimer.singleShot(0, lambda: self.state_changed.emit(self.state, self.message))

    @property
    def can_generate(self) -> bool:
        return True

    def ensure_ready(self, callback: Callable[[bool, str], None]) -> None:
        self.diag.emit("mock ensure_ready")
        QTimer.singleShot(0, lambda: callback(True, self.message))

    def reconnect(self, reason: str) -> None:
        self.diag.emit(f"mock yêu cầu kết nối lại: {reason}")
        self.jobs_lost.emit(f"mock kết nối lại: {reason}")

    def start_video(self, job_id: str, options: dict[str, Any], callback: ResultCallback) -> None:
        def run() -> None:
            if job_id in self._jobs:
                callback({"ok": True, "code": "ALREADY_EXISTS", "message": "đã tồn tại", "data": self._jobs[job_id].item()}, "")
                return
            job = _MockJob(job_id=job_id, options=dict(options), media_id=f"mock-{job_id}")
            self._jobs[job_id] = job
            self.diag.emit(
                "mock startVideo "
                f"job_id={job_id} model={options.get('modelDisplayName')} "
                f"duration={options.get('durationSeconds')} prompt_len={len(str(options.get('prompt') or ''))}"
            )
            callback({"ok": True, "code": "OK", "message": "mock đã nhận job", "data": job.item()}, "")
            QTimer.singleShot(self._generation_ms, lambda job_id=job_id: self._finish(job_id))

        QTimer.singleShot(0, run)

    def list_jobs(self, callback: ResultCallback) -> None:
        QTimer.singleShot(0, lambda: callback({"ok": True, "code": "OK", "message": "danh sách job mock", "data": [j.item() for j in self._jobs.values()]}, ""))

    def read_chunk(self, job_id: str, offset: int, length: int, callback: ResultCallback) -> None:
        def run() -> None:
            job = self._jobs.get(job_id)
            if job is None or not job.b64:
                callback({"ok": False, "code": "NOT_FOUND", "message": "không tìm thấy dữ liệu mock"}, "")
                return
            chunk = job.b64[int(offset): int(offset) + int(length)]
            callback({"ok": True, "code": "OK", "message": "chunk mock", "data": {"chunk": chunk, "offset": int(offset), "total": len(job.b64)}}, "")

        QTimer.singleShot(0, run)

    def release(self, job_id: str, callback: ResultCallback) -> None:
        def run() -> None:
            # Đã đọc xong: bỏ hẳn job khỏi bộ nhớ.
            self._jobs.pop(job_id, None)
            callback({"ok": True, "code": "OK", "message": "mock đã giải phóng"}, "")

        QTimer.singleShot(0, run)

    def _finish(self, job_id: str) -> None:
        job = self._jobs.get(job_id)
        if job is None or job.status != "running":
            return
        payload = _mock_mp4()
        job.b64 = base64.b64encode(payload).decode("ascii")
        job.status = "done"
        job.finished_at = int(time.time() * 1000)
        self.diag.emit(f"mock xong job job_id={job_id} bytes={len(payload)} base64={len(job.b64)}")
