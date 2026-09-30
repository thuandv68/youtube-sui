"""Tạo video qua Muse: lần lượt từng dòng, gửi 1 prompt → chờ video → tải về → ghi CSV → dòng kế."""

from __future__ import annotations

import functools
import os
import time
import traceback
import uuid
from pathlib import Path
from typing import Any, Protocol

from PySide6.QtCore import QObject, QTimer, Signal

from features.footage.project.beat_csv_writer import update_beat_asset_usage
from features.generation.application.video_logger import VideoLogger, compact
from features.generation.domain.models import (
    JOB_DONE,
    JOB_DOWNLOADING,
    JOB_ERROR,
    JOB_GENERATING,
    JOB_PENDING,
    VideoJob,
    expected_frame_size,
)
from features.generation.domain.mp4_probe import inspect_mp4
from features.generation.domain.muse import (
    MUSE_EXPECTED_SECONDS,
    MUSE_JOB_LABEL,
    MUSE_PROVIDER,
    MUSE_TIMEOUT_SECONDS,
    build_muse_message,
    prompt_match_key,
)
from features.generation.project.csv_loader import output_dir_for_csv, video_path_for
from features.generation.project.job_store import acquire_run_lock, refresh_run_lock, release_run_lock

POLL_INTERVAL_MS = 5000
# Nghỉ ngắn giữa hai tin để Muse kết thúc lượt trả lời trước.
REST_BETWEEN_JOBS_MS = 5000
# Mỗi lần Bắt đầu tạo mở đoạn chat phụ mới, gửi đủ số video này thì mở đoạn chat khác
# (Muse khuyên 10–15 clip/đoạn chat: context đầy thì chậm và dễ quên quy tắc).
VIDEOS_PER_CHAT = 12
# Gửi lỗi liên tiếp (mất đăng nhập, Muse không nhận tin...) thì dừng hàng đợi.
MAX_SEND_FAILURES = 3
MIME_EXT = {"video/mp4": "mp4", "video/webm": "webm", "video/quicktime": "mov"}


def _guarded(method):
    """Callback từ Qt: lỗi Python bất ngờ ghi vào file log thay vì mất trong stderr."""

    @functools.wraps(method)
    def wrapper(self, *args, **kwargs):
        try:
            return method(self, *args, **kwargs)
        except Exception as exc:  # noqa: BLE001
            self.logger.write("DIAG", f"EXCEPTION trong {method.__name__}:\n{traceback.format_exc()}")
            self.log_message.emit("ERROR", f"Lỗi nội bộ Muse ({method.__name__}): {exc!r}. Xem file log.")
            return None

    return wrapper


class MuseClientLike(Protocol):
    def ensure_ready(self, callback: Any) -> None: ...  # noqa: E704
    def open_new_chat(self, callback: Any) -> None: ...  # noqa: E704
    def send_message(self, message: str, key: str, callback: Any) -> None: ...  # noqa: E704
    def poll(self, key: str, callback: Any) -> None: ...  # noqa: E704
    def download_video(self, key: str, index: int, callback: Any) -> None: ...  # noqa: E704


class MuseRunner(QObject):
    """Hàng đợi 1 luồng. Dừng = không gửi tin mới; video đang tạo vẫn được chờ và tải về."""

    job_changed = Signal(object)
    log_message = Signal(str, str)
    running_changed = Signal(bool)
    alert = Signal(str, str)

    def __init__(self, client: MuseClientLike, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.client = client
        self.csv_path: Path | None = None
        self.running = False
        self.stopping = False
        self._queue: list[VideoJob] = []
        self._active: VideoJob | None = None
        self._key = ""
        self._last_reply = ""
        # Chỉ poll sau khi Muse xác nhận đã nhận tin: tránh bắt nhầm video của lần gửi cùng prompt trước đó.
        self._sent = False
        self._send_failures = 0
        # Số tin đã gửi trong đoạn chat hiện tại; -1 = chưa mở đoạn chat nào cho phiên này.
        self._chat_sent = -1
        self._lock_owner = f"muse-{os.getpid()}-{uuid.uuid4().hex[:8]}"
        self._lock_held = False
        self.logger = VideoLogger()
        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(POLL_INTERVAL_MS)
        self._poll_timer.timeout.connect(self._poll)
        self._polling = False
        self._next_timer = QTimer(self)
        self._next_timer.setSingleShot(True)
        self._next_timer.timeout.connect(self._next)
        diag = getattr(client, "diag", None)
        if diag is not None:
            diag.connect(lambda message: self._diag(f"muse: {message}"))

    # ---------- lệnh từ UI ----------

    def set_project(self, csv_path: str | Path) -> None:
        self.csv_path = Path(csv_path).resolve()
        log_path = self.logger.start(self.csv_path)
        self._diag(f"muse output_dir={output_dir_for_csv(self.csv_path)}")
        self.log_message.emit("INFO", f"Log chi tiết Muse: {log_path}")

    def record(self, level: str, message: str) -> None:
        self._log(level, message)

    def enqueue(self, jobs: list[VideoJob], *, allow_resubmit: bool = False) -> int:
        if self.csv_path is None:
            return 0
        added = 0
        for job in jobs:
            if job is self._active or job in self._queue:
                continue
            job.status = JOB_PENDING
            job.error = ""
            job.allow_resubmit = allow_resubmit
            self._queue.append(job)
            self.job_changed.emit(job)
            added += 1
        if added and not self.running:
            self._begin()
        return added

    def stop(self) -> None:
        if not self.running:
            return
        self.stopping = True
        self._next_timer.stop()
        dropped, self._queue = self._queue, []
        for job in dropped:
            self.job_changed.emit(job)
        if self._active is not None:
            self._log("INFO", f"Đã dừng gửi tin mới. Đang chờ Muse trả video {self._active.asset_id}.")
        self._finish_if_idle()

    def shutdown(self) -> None:
        """Đóng app: bỏ hàng đợi, không chờ video đang tạo, nhả khóa CSV."""
        self.stop()
        self._release_lock()

    def active_count(self) -> int:
        return 1 if self._active is not None else 0

    def queued_count(self) -> int:
        return len(self._queue)

    def is_queued(self, job: VideoJob) -> bool:
        return job in self._queue

    # ---------- vòng chạy ----------

    def _begin(self) -> None:
        assert self.csv_path is not None
        try:
            ok, holder = acquire_run_lock(self.csv_path, self._lock_owner)
        except OSError as exc:
            ok, holder = True, {}
            self._diag(f"không ghi được khóa CSV (bỏ qua): {exc!r}")
        if not ok:
            message = (
                f"CSV này đang được một phiên tạo video khác dùng (pid {holder.get('pid')}). "
                "Chờ phiên đó xong rồi bấm Bắt đầu tạo."
            )
            self._log("ERROR", message)
            self.alert.emit("ERROR", message)
            dropped, self._queue = self._queue, []
            for job in dropped:
                self.job_changed.emit(job)
            return
        self._lock_held = True
        self.running = True
        self.stopping = False
        self._send_failures = 0
        self._chat_sent = -1
        self.running_changed.emit(True)
        self._log("INFO", f"Bắt đầu tạo {len(self._queue)} video bằng Muse (16:9, lần lượt từng video).")
        self._poll_timer.start()
        self._next()

    @_guarded
    def _next(self) -> None:
        if self._active is not None:
            return
        if self.stopping or not self._queue:
            self._finish_if_idle()
            return
        job = self._queue[0]
        if not job.allow_resubmit and self.csv_path is not None:
            existing = video_path_for(self.csv_path, job.asset_id)
            if existing.is_file():
                self._queue.pop(0)
                job.status = JOB_DONE
                job.path = str(existing)
                self._log("INFO", f"{job.asset_id} đã có file {existing.name}, không gửi lại.")
                self.job_changed.emit(job)
                self._next()
                return
        if self._chat_sent < 0 or self._chat_sent >= VIDEOS_PER_CHAT:
            self._log("INFO", f"Mở đoạn chat Muse mới (tối đa {VIDEOS_PER_CHAT} video/đoạn chat).")
            self._chat_sent = 0
            self.client.open_new_chat(self._on_ready)
            return
        self.client.ensure_ready(self._on_ready)

    @_guarded
    def _on_ready(self, ok: bool, message: str) -> None:
        if self.stopping or not self._queue or self._active is not None:
            self._finish_if_idle()
            return
        if not ok:
            self._log("ERROR", f"Không dùng được Muse: {message}")
            self.alert.emit("ERROR", message)
            self.stop()
            return
        self._submit(self._queue.pop(0))

    def _submit(self, job: VideoJob) -> None:
        now = time.time()
        # Tin đầu tiên của đoạn chat mới kèm phần nhắc quy tắc; gửi lỗi thì tin kế tiếp vẫn là tin đầu.
        first_in_chat = self._chat_sent == 0
        message = build_muse_message(job.prompt, first_in_chat=first_in_chat)
        self._key = prompt_match_key(job.prompt)
        self._last_reply = ""
        self._sent = False
        self._active = job
        job.allow_resubmit = False
        job.status = JOB_GENERATING
        job.error = ""
        job.started_at = now
        job.finished_at = 0.0
        job.expected_seconds = MUSE_EXPECTED_SECONDS
        job.label = MUSE_JOB_LABEL
        job.media = {}
        self.job_changed.emit(job)
        self._log("INFO", f"Gửi {job.asset_id} lên Muse.")
        self._diag(f"send {job.asset_id} row={job.row_number} key={self._key!r} message={compact(message)}")
        self.client.send_message(message, self._key, lambda ok, error, job=job: self._on_sent(job, ok, error))

    @_guarded
    def _on_sent(self, job: VideoJob, ok: bool, error: str) -> None:
        if job is not self._active:
            return
        if ok:
            self._send_failures = 0
            self._chat_sent += 1
            self._sent = True
            self._diag(f"Muse đã nhận tin {job.asset_id}")
            return
        self._send_failures += 1
        self._fail(job, f"Không gửi được tin: {error}")
        if self._send_failures >= MAX_SEND_FAILURES and not self.stopping:
            message = f"Gửi tin lỗi {self._send_failures} lần liên tiếp, dừng hàng đợi. Kiểm tra tab Đăng nhập Muse."
            self._log("ERROR", message)
            self.alert.emit("ERROR", message)
            self.stop()
            return
        self._schedule_next()

    @_guarded
    def _poll(self) -> None:
        if self._lock_held and self.csv_path is not None:
            try:
                refresh_run_lock(self.csv_path, self._lock_owner)
            except OSError as exc:
                self._diag(f"không làm mới được khóa CSV: {exc!r}")
        job = self._active
        if job is None or job.status != JOB_GENERATING or self._polling or not self._sent:
            return
        if time.time() - job.started_at > MUSE_TIMEOUT_SECONDS:
            reply = f" Muse trả lời: \"{self._last_reply[:200]}\"" if self._last_reply else ""
            self._fail(job, f"Quá {MUSE_TIMEOUT_SECONDS // 60} phút chưa có video.{reply}")
            self._schedule_next()
            return
        self._polling = True
        self.client.poll(self._key, lambda result, error, job=job: self._on_poll(job, result, error))

    @_guarded
    def _on_poll(self, job: VideoJob, result: dict[str, Any] | None, error: str) -> None:
        self._polling = False
        if job is not self._active or job.status != JOB_GENERATING:
            return
        if error or not (result or {}).get("ok"):
            self._diag(f"poll {job.asset_id} lỗi: {error or compact(result)}")
            return
        data = (result or {}).get("data") or {}
        texts = [str(t) for t in data.get("texts") or []]
        reply = " | ".join(texts)
        if reply != self._last_reply:
            self._last_reply = reply
            self._diag(f"poll {job.asset_id}: {compact(data)}")
            if texts:
                self._log("INFO", f"Muse ({job.asset_id}): {texts[-1][:160]}")
        videos = [v for v in data.get("videos") or [] if isinstance(v, dict)]
        ready = [i for i, v in enumerate(videos) if v.get("has_src")]
        if not ready:
            return
        index = ready[0]
        if len(videos) > 1:
            self._log("WARN", f"{job.asset_id}: Muse trả {len(videos)} video, lấy video đầu tiên.")
        job.status = JOB_DOWNLOADING
        job.media = {"label": videos[index].get("label")}
        seconds = int(time.time() - job.started_at)
        self._log("INFO", f"Muse tạo xong {job.asset_id} sau {seconds}s, đang tải về.")
        self.job_changed.emit(job)
        self.client.download_video(self._key, index, lambda payload, err, info, job=job: self._on_downloaded(job, payload, err, info))

    @_guarded
    def _on_downloaded(self, job: VideoJob, payload: bytes | None, error: str, info: dict[str, Any]) -> None:
        if job is not self._active:
            return
        self._diag(f"download {job.asset_id}: error={error!r} bytes={len(payload or b'')} info={compact(info)}")
        if error or not payload:
            self._fail(job, f"Không tải được video: {error or 'rỗng'}")
            self._schedule_next()
            return
        mp4 = inspect_mp4(payload)
        if not mp4.get("ok"):
            self._fail(job, "File video Muse trả về không hợp lệ")
            self._schedule_next()
            return
        expected = expected_frame_size("16:9", "720p")
        if (mp4.get("width"), mp4.get("height")) != expected:
            self._log("WARN", f"{job.asset_id}: kích thước {mp4.get('width')}×{mp4.get('height')} khác chuẩn {expected[0]}×{expected[1]}.")
        assert self.csv_path is not None
        ext = MIME_EXT.get(str(info.get("mime") or ""), "mp4")
        out_path = video_path_for(self.csv_path, job.asset_id, ext)
        try:
            out_path.parent.mkdir(parents=True, exist_ok=True)
            tmp_path = out_path.with_name(out_path.name + ".part")
            tmp_path.write_bytes(payload)
            tmp_path.replace(out_path)
        except OSError as exc:
            self._fail(job, f"Không ghi được file video: {exc}")
            self._schedule_next()
            return
        job.path = str(out_path)
        job.media.update(width=mp4.get("width"), height=mp4.get("height"), duration=mp4.get("duration"), bytes=len(payload))
        try:
            update_beat_asset_usage(
                self.csv_path, row_number=job.row_number, asset_id=job.asset_id, provider=MUSE_PROVIDER, path=job.path,
            )
        except (OSError, ValueError) as exc:
            self._log("WARN", f"Đã lưu {out_path.name} nhưng không ghi được CSV: {exc}")
        job.status = JOB_DONE
        job.finished_at = time.time()
        self._active = None
        self.job_changed.emit(job)
        self._log(
            "SUCCESS",
            f"Xong {job.asset_id} · {mp4.get('width')}×{mp4.get('height')} · {mp4.get('duration')}s · "
            f"{round(len(payload) / 1_048_576, 1)} MB",
        )
        self._schedule_next()

    # ---------- trạng thái ----------

    def _schedule_next(self) -> None:
        if self.stopping or not self._queue:
            self._finish_if_idle()
            return
        self._next_timer.start(REST_BETWEEN_JOBS_MS)

    def _fail(self, job: VideoJob, message: str) -> None:
        job.status = JOB_ERROR
        job.error = message
        job.finished_at = time.time()
        if job is self._active:
            self._active = None
        self.job_changed.emit(job)
        self._log("ERROR", f"Lỗi {job.asset_id}: {message}")

    def _finish_if_idle(self) -> None:
        if not self.running or self._active is not None:
            return
        if self._queue and not self.stopping:
            return
        self.running = False
        self.stopping = False
        self._poll_timer.stop()
        self._next_timer.stop()
        self._release_lock()
        self._log("INFO", "Đã dừng tạo video Muse.")
        self.running_changed.emit(False)

    def _release_lock(self) -> None:
        if self._lock_held and self.csv_path is not None:
            try:
                release_run_lock(self.csv_path, self._lock_owner)
            except OSError as exc:
                self._diag(f"không xóa được khóa CSV: {exc!r}")
        self._lock_held = False

    def _log(self, level: str, message: str) -> None:
        self.logger.write(level, message)
        self.log_message.emit(level, message)

    def _diag(self, message: str) -> None:
        self.logger.write("DIAG", message)
