"""Điều phối tạo video VEO3: hàng đợi, chạy song song, poll, tải về, ghi CSV."""

from __future__ import annotations

import base64
import binascii
import time
from pathlib import Path
from typing import Any, Protocol

from PySide6.QtCore import QObject, QTimer, Signal

from features.footage.project.beat_csv_writer import update_beat_asset_usage
from features.generation.domain.models import (
    JOB_DONE,
    JOB_DOWNLOADING,
    JOB_ERROR,
    JOB_GENERATING,
    JOB_PENDING,
    OUTPUT_PROVIDER,
    VideoJob,
    VideoSettings,
    classify_error,
    model_spec,
)
from features.generation.domain.mp4_probe import inspect_mp4
from features.generation.project.job_store import load_inflight, save_inflight

POLL_INTERVAL_MS = 5000
CHUNK_CHARS = 1024 * 1024  # chia hết cho 4
JOB_TIMEOUT_SEC = 12 * 60
LOST_JOB_MESSAGE = "Mất kết nối khi đang tạo. Video có thể đã nằm trong Gallery Flow; tạo lại sẽ tốn credit."
MIME_EXT = {"video/mp4": "mp4", "video/webm": "webm", "video/quicktime": "mov"}


class BridgeClient(Protocol):
    def ensure_ready(self, tool_url: str, callback: Any) -> None: ...
    def start_video(self, job_id: str, options: dict[str, Any], callback: Any) -> None: ...
    def list_jobs(self, callback: Any) -> None: ...
    def read_chunk(self, job_id: str, offset: int, length: int, callback: Any) -> None: ...
    def release(self, job_id: str, callback: Any) -> None: ...


def output_dir_for_csv(csv_path: str | Path) -> Path:
    return Path(csv_path).resolve().parent / "veo3"


def mark_lost_jobs(jobs: list[VideoJob], csv_path: str | Path) -> int:
    """Job từng được gửi lên Flow nhưng app chưa nhận video (app/tab bị tắt) → báo lỗi, không tự tạo lại."""
    inflight = load_inflight(csv_path)
    count = 0
    for job in jobs:
        if job.status != JOB_DONE and job.asset_id in inflight:
            job.status = JOB_ERROR
            job.error = LOST_JOB_MESSAGE
            count += 1
    return count


class VideoRunner(QObject):
    """Chạy các VideoJob qua YTS Bridge. Stop chỉ ngừng gửi job mới; job đang tạo vẫn được chờ và tải về."""

    job_changed = Signal(object)
    log_message = Signal(str, str)
    running_changed = Signal(bool)

    def __init__(self, bridge: BridgeClient, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.bridge = bridge
        self.csv_path: Path | None = None
        self.output_dir: Path | None = None
        self.settings = VideoSettings()
        self.tool_url = ""
        self.running = False
        self.stopping = False
        self._waiting_bridge = False
        self._queue: list[VideoJob] = []
        self._active: list[VideoJob] = []
        self._download_queue: list[VideoJob] = []
        self._downloading = False
        self._chunks: list[str] = []
        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(POLL_INTERVAL_MS)
        self._poll_timer.timeout.connect(self._poll)

    # ---------- lệnh từ UI ----------

    def set_project(self, csv_path: str | Path) -> None:
        self.csv_path = Path(csv_path).resolve()
        self.output_dir = output_dir_for_csv(self.csv_path)

    def enqueue(self, jobs: list[VideoJob], settings: VideoSettings, tool_url: str) -> int:
        """Thêm job vào hàng đợi và chạy nếu đang rảnh. Trả số job được thêm."""
        if self.csv_path is None:
            return 0
        if not self.running:
            self.settings = settings.normalized()
            self.tool_url = tool_url
        added = 0
        for job in jobs:
            if job.is_active or job in self._queue:
                continue
            job.status = JOB_PENDING
            job.error = ""
            self._queue.append(job)
            self.job_changed.emit(job)
            added += 1
        if added and not self.running:
            self._begin()
        elif added and not self._waiting_bridge:
            self._fill()
        return added

    def stop(self) -> None:
        if not self.running:
            return
        self.stopping = True
        dropped, self._queue = self._queue, []
        for job in dropped:
            self.job_changed.emit(job)
        if self._active:
            self.log_message.emit("INFO", f"Đã dừng gửi video mới. Đang chờ {len(self._active)} video đang tạo xong.")
        self._check_finished()

    def active_count(self) -> int:
        return len(self._active)

    def is_queued(self, job: VideoJob) -> bool:
        return job in self._queue

    def on_bridge_reset(self, reason: str) -> None:
        """Trang tool bị tải lại/crash: job đang chạy trong tool đã mất, không tự gửi lại."""
        lost = list(self._active)
        if not lost:
            return
        self.log_message.emit("WARN", f"{reason}: {len(lost)} video đang tạo bị mất kết nối.")
        for job in lost:
            self._fail(job, LOST_JOB_MESSAGE, keep_inflight=True)
        # Lời gọi readChunk đang dở (nếu có) vẫn sẽ gọi callback (lỗi/timeout) và tự nhả _downloading.
        if self.running and not self.stopping and self._queue:
            self._waiting_bridge = True
            self.bridge.ensure_ready(self.tool_url, self._on_bridge_ready)
        else:
            self._check_finished()

    # ---------- vòng chạy ----------

    def _begin(self) -> None:
        self.running = True
        self.stopping = False
        self._waiting_bridge = True
        self.running_changed.emit(True)
        spec = model_spec(self.settings.model)
        self.log_message.emit(
            "INFO",
            f"Bắt đầu tạo {len(self._queue)} video · {spec.display_name} · {self.settings.aspect_ratio} · "
            f"{self.settings.resolution} · {self.settings.duration}s · {self.settings.concurrency} luồng.",
        )
        self.bridge.ensure_ready(self.tool_url, self._on_bridge_ready)

    def _on_bridge_ready(self, ok: bool, message: str) -> None:
        self._waiting_bridge = False
        if not ok:
            self.log_message.emit("ERROR", f"Không dùng được YTS Bridge: {message}")
            dropped, self._queue = self._queue, []
            for job in dropped:
                self.job_changed.emit(job)
            self._check_finished()
            return
        self.log_message.emit("INFO", message)
        if not self._poll_timer.isActive():
            self._poll_timer.start()
        self._fill()

    def _fill(self) -> None:
        while not self.stopping and self._queue and len(self._active) < self.settings.concurrency:
            job = self._queue.pop(0)
            self._submit(job)
        self._check_finished()

    def _submit(self, job: VideoJob) -> None:
        now = time.time()
        job.status = JOB_GENERATING
        job.error = ""
        job.started_at = now
        job.finished_at = 0.0
        job.bridge_job_id = f"{job.asset_id}_{int(now * 1000)}"
        job.expected_seconds = model_spec(self.settings.model).expected_seconds
        job.label = self.settings.label()
        self._active.append(job)
        self._remember_inflight(job)
        self.job_changed.emit(job)
        self.log_message.emit("INFO", f"Gửi {job.asset_id} lên Flow.")
        options = self.settings.generate_options(job.prompt)
        self.bridge.start_video(job.bridge_job_id, options, lambda result, error, job=job: self._on_started(job, result, error))

    def _on_started(self, job: VideoJob, result: dict[str, Any] | None, error: str) -> None:
        if job not in self._active or job.status != JOB_GENERATING:
            return
        if error or not result or not result.get("ok"):
            message = error or str((result or {}).get("message") or "startVideo không OK")
            # Chưa tạo được job trong tool nên không tốn credit, không cần giữ inflight.
            self._fail(job, f"Không gửi được: {message}", keep_inflight=False)
            self._fill()

    def _poll(self) -> None:
        if not any(job.status == JOB_GENERATING for job in self._active):
            self._check_finished()
            return
        self.bridge.list_jobs(self._on_list)

    def _on_list(self, result: dict[str, Any] | None, error: str) -> None:
        if error or not result or not result.get("ok"):
            self.log_message.emit("WARN", f"Không đọc được trạng thái job: {error or (result or {}).get('message')}")
            return
        by_id = {item.get("jobId"): item for item in result.get("data") or [] if isinstance(item, dict)}
        now = time.time()
        for job in [j for j in self._active if j.status == JOB_GENERATING]:
            item = by_id.get(job.bridge_job_id)
            if item is None:
                if now - job.started_at > 30:
                    self._fail(job, LOST_JOB_MESSAGE, keep_inflight=True)
                continue
            status = item.get("status")
            if status == "running":
                if now - job.started_at > JOB_TIMEOUT_SEC:
                    self._fail(job, "Quá thời gian chờ. Video có thể vẫn đang tạo trong Flow.", keep_inflight=True)
                continue
            if status == "done":
                job.status = JOB_DOWNLOADING
                job.media = {"mimeType": item.get("mimeType"), "mediaId": item.get("mediaId")}
                seconds = _seconds_between(item.get("startedAt"), item.get("finishedAt"))
                self.log_message.emit("INFO", f"Flow tạo xong {job.asset_id}" + (f" sau {seconds}s." if seconds else "."))
                self._download_queue.append(job)
                self.job_changed.emit(job)
                continue
            err = item.get("error") if isinstance(item.get("error"), dict) else {}
            raw = str(err.get("message") or "Flow báo lỗi")
            self.log_message.emit("ERROR", f"{job.asset_id}: {err.get('name') or 'Error'}: {raw}")
            self._fail(job, f"{classify_error(raw)} ({raw})", keep_inflight=False)
        self._download_next()
        self._fill()

    # ---------- tải video về ----------

    def _download_next(self) -> None:
        if self._downloading or not self._download_queue:
            return
        job = self._download_queue.pop(0)
        self._downloading = True
        self._chunks = []
        self._read(job, 0)

    def _read(self, job: VideoJob, offset: int) -> None:
        self.bridge.read_chunk(
            job.bridge_job_id, offset, CHUNK_CHARS,
            lambda result, error, job=job, offset=offset: self._on_chunk(job, offset, result, error),
        )

    def _on_chunk(self, job: VideoJob, offset: int, result: dict[str, Any] | None, error: str) -> None:
        if job not in self._active:
            self._after_download()
            return
        if error or not result or not result.get("ok"):
            message = error or str((result or {}).get("message") or "readChunk lỗi")
            self._fail(job, f"Không tải được video: {message}", keep_inflight=True)
            self._after_download()
            return
        data = result.get("data") or {}
        chunk = str(data.get("chunk") or "")
        total = int(data.get("total") or 0)
        self._chunks.append(chunk)
        if chunk and offset + len(chunk) < total:
            self._read(job, offset + len(chunk))
            return
        self._save_video(job, "".join(self._chunks), total)
        self._chunks = []

    def _save_video(self, job: VideoJob, b64: str, total: int) -> None:
        if len(b64) != total:
            self._fail(job, f"Dữ liệu video thiếu ({len(b64)}/{total})", keep_inflight=True)
            self._after_download()
            return
        try:
            payload = base64.b64decode(b64, validate=True)
        except (binascii.Error, ValueError) as exc:
            self._fail(job, f"Dữ liệu video lỗi: {exc}", keep_inflight=True)
            self._after_download()
            return
        info = inspect_mp4(payload)
        if not info.get("ok"):
            self._fail(job, "File video Flow trả về không hợp lệ", keep_inflight=True)
            self._after_download()
            return
        assert self.output_dir is not None and self.csv_path is not None
        ext = MIME_EXT.get(str(job.media.get("mimeType") or ""), "mp4")
        out_path = self.output_dir / f"{job.asset_id}.{ext}"
        try:
            self.output_dir.mkdir(parents=True, exist_ok=True)
            tmp_path = out_path.with_name(out_path.name + ".part")
            tmp_path.write_bytes(payload)
            tmp_path.replace(out_path)
        except OSError as exc:
            self._fail(job, f"Không ghi được file video: {exc}", keep_inflight=True)
            self._after_download()
            return

        job.path = str(out_path)
        job.media.update(width=info.get("width"), height=info.get("height"), duration=info.get("duration"), bytes=len(payload))
        try:
            update_beat_asset_usage(
                self.csv_path, row_number=job.row_number, asset_id=job.asset_id,
                provider=OUTPUT_PROVIDER, path=job.path,
            )
        except (OSError, ValueError) as exc:
            self.log_message.emit("WARN", f"Đã lưu {out_path.name} nhưng không ghi được CSV: {exc}")

        job.status = JOB_DONE
        job.finished_at = time.time()
        self._active.remove(job)
        self._forget_inflight(job)
        self.job_changed.emit(job)
        self.log_message.emit(
            "SUCCESS",
            f"Xong {job.asset_id} · {info.get('width')}×{info.get('height')} · {info.get('duration')}s · "
            f"{round(len(payload) / 1_048_576, 1)} MB",
        )
        self.bridge.release(job.bridge_job_id, lambda result, error: None)
        self._after_download()

    def _after_download(self) -> None:
        self._downloading = False
        self._download_next()
        self._fill()

    # ---------- trạng thái ----------

    def _fail(self, job: VideoJob, message: str, *, keep_inflight: bool) -> None:
        job.status = JOB_ERROR
        job.error = message
        job.finished_at = time.time()
        if job in self._active:
            self._active.remove(job)
        if job in self._download_queue:
            self._download_queue.remove(job)
        if not keep_inflight:
            self._forget_inflight(job)
        self.job_changed.emit(job)
        self.log_message.emit("ERROR", f"Lỗi {job.asset_id}: {message}")

    def _check_finished(self) -> None:
        if not self.running or self._waiting_bridge:
            return
        if self._active or self._downloading or self._download_queue:
            return
        if self._queue and not self.stopping:
            return
        self.running = False
        self.stopping = False
        self._poll_timer.stop()
        self.log_message.emit("INFO", "Đã dừng tạo video.")
        self.running_changed.emit(False)

    def _remember_inflight(self, job: VideoJob) -> None:
        if self.csv_path is None:
            return
        inflight = load_inflight(self.csv_path)
        inflight[job.asset_id] = {
            "bridge_job_id": job.bridge_job_id,
            "submitted_at": job.started_at,
            "model": self.settings.model,
        }
        save_inflight(self.csv_path, inflight)

    def _forget_inflight(self, job: VideoJob) -> None:
        if self.csv_path is None:
            return
        inflight = load_inflight(self.csv_path)
        if inflight.pop(job.asset_id, None) is not None:
            save_inflight(self.csv_path, inflight)


def _seconds_between(start: Any, end: Any) -> int:
    try:
        return max(0, round((float(end) - float(start)) / 1000))
    except (TypeError, ValueError):
        return 0
