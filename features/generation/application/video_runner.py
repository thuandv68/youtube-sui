"""Điều phối tạo video VEO3: hàng đợi, poll, tải về, ghi CSV, lưu/khôi phục hàng đợi, tự nghỉ khi Flow từ chối."""

from __future__ import annotations

import base64
import binascii
import functools
import os
import random
import time
import traceback
import uuid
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
    GenerationFeatures,
    VideoJob,
    VideoSettings,
    classify_error,
    error_halts_queue,
    error_is_recoverable,
    expected_frame_size,
    model_spec,
)
from features.generation.application.video_logger import VideoLogger, compact
from features.generation.domain.mp4_probe import inspect_mp4
from features.generation.project.csv_loader import output_dir_for_csv, video_path_for
from features.generation.project.job_store import (
    acquire_run_lock,
    clear_queue,
    load_inflight,
    refresh_run_lock,
    release_run_lock,
    save_inflight,
    save_queue,
)

POLL_INTERVAL_MS = 5000
CHUNK_CHARS = 1024 * 1024  # chia hết cho 4
# Job không còn trong listJobs quá lâu sau khi gửi → tool đã mất job (reload/crash).
MISSING_GRACE_SEC = 30
LOST_JOB_MESSAGE = "Mất kết nối khi đang tạo. Video có thể đã nằm trong Gallery Flow; tạo lại sẽ tốn credit."
# Lỗi "bất thường"/giới hạn tốc độ: mỗi video tự tạo lại tối đa 2 lần, 3 lần liên tiếp thì dừng hàng đợi.
MAX_AUTO_RETRY_PER_JOB = 2
MAX_ANOMALY_STREAK = 3
ANOMALY_COOLDOWN_SEC = 120
# listJobs lỗi liên tục quá lâu khi còn video đang tạo → coi như mất kết nối, mở lại tool.
BRIDGE_UNRESPONSIVE_SEC = 90
# Flow từ chối liên tục (chặn cả phiên theo đợt; log 2026-09-28 có đợt > 1,5 giờ, xác minh tay không gỡ được):
# tự nghỉ tăng dần rồi thử 1 video; hết các lần nghỉ vẫn bị từ chối thì dừng và giữ hàng đợi để khôi phục.
COOLDOWN_STEPS_MIN = (10, 20, 40, 60, 60, 60)
RESUBMIT_BLOCKED_MESSAGE = (
    "Đã gửi lên Flow trước đó và chưa rõ kết quả (có thể đã có video trong Gallery Flow). "
    "Không tự gửi lại; bấm ↻ nếu chắc chắn muốn tạo lại."
)
MIME_EXT = {"video/mp4": "mp4", "video/webm": "webm", "video/quicktime": "mov"}


def _guarded(method):
    """Callback từ Qt/bridge: lỗi Python bất ngờ phải vào file log thay vì mất trong stderr."""

    @functools.wraps(method)
    def wrapper(self, *args, **kwargs):
        try:
            return method(self, *args, **kwargs)
        except Exception as exc:  # noqa: BLE001
            self.logger.write("DIAG", f"EXCEPTION trong {method.__name__}:\n{traceback.format_exc()}")
            self.log_message.emit("ERROR", f"Lỗi nội bộ VEO3 ({method.__name__}): {exc!r}. Xem file log VEO3.")
            return None

    return wrapper


class BridgeClient(Protocol):
    def ensure_ready(self, tool_url: str, callback: Any) -> None: ...  # noqa: E704
    def start_video(self, job_id: str, options: dict[str, Any], callback: Any) -> None: ...
    def list_jobs(self, callback: Any) -> None: ...
    def read_chunk(self, job_id: str, offset: int, length: int, callback: Any) -> None: ...
    def release(self, job_id: str, callback: Any) -> None: ...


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
    # (đang tạm nghỉ vì Flow từ chối?, lý do): trang VEO3 hiện banner giờ thử lại + "Thử ngay".
    cooldown_changed = Signal(bool, str)
    # Lỗi cần người dùng chú ý (hiện banner, ngoài dòng nhật ký): (level, message).
    alert = Signal(str, str)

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
        # Job đã báo "Quá thời gian" nhưng vẫn đang chạy trong tool: nếu xong muộn vẫn tải về.
        self._overdue: list[VideoJob] = []
        self._download_queue: list[VideoJob] = []
        self._downloading = False
        self._chunks: list[str] = []
        self._next_submit_at = 0.0
        self._rest_timer = QTimer(self)
        self._rest_timer.setSingleShot(True)
        self._rest_timer.timeout.connect(self._fill)
        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(POLL_INTERVAL_MS)
        self._poll_timer.timeout.connect(self._poll)
        self.logger = VideoLogger()
        # Trạng thái cuối cùng đã ghi log của từng bridge job, để chỉ ghi khi đổi trạng thái.
        self._seen_status: dict[str, str] = {}
        self._last_heartbeat = 0.0
        self._auto_retries: dict[str, int] = {}
        self._anomaly_streak = 0
        self.features = GenerationFeatures()
        self.cooling_down = False
        self.cooldown_reason = ""
        self.cooldown_until = 0.0
        # Số lần nghỉ liên tiếp chưa có video nào thành công (chỉ số vào COOLDOWN_STEPS_MIN).
        self.cooldown_attempt = 0
        self._cooldown_timer = QTimer(self)
        self._cooldown_timer.setSingleShot(True)
        self._cooldown_timer.timeout.connect(self._on_cooldown_elapsed)
        # Hết giờ nghỉ / bấm Thử ngay: gửi đúng 1 video thử, xong mới chạy tiếp hàng đợi.
        self._probe_pending = False
        self._probe_job: VideoJob | None = None
        self._list_error_since = 0.0
        self._lock_owner = f"{os.getpid()}-{uuid.uuid4().hex[:8]}"
        self._lock_held = False
        # Đóng app: không xóa file hàng đợi để lần sau khôi phục.
        self._persist_frozen = False
        diag = getattr(bridge, "diag", None)
        if diag is not None:
            diag.connect(lambda message: self._diag(f"bridge: {message}"))

    # ---------- lệnh từ UI ----------

    def set_options(self, features: GenerationFeatures) -> None:
        """Áp công tắc chức năng; phần bridge được chuyển cho FlowBridgeClient."""
        self.features = features
        set_bridge = getattr(self.bridge, "set_options", None)
        if set_bridge is not None:
            set_bridge(pairing=features.bridge_pairing, auto_reconnect=features.auto_reconnect)
        if not features.queue_persistence and self.csv_path is not None and not self.running:
            clear_queue(self.csv_path)
        self._diag(f"tùy chọn: {vars(features)}")

    def set_project(self, csv_path: str | Path) -> None:
        self.csv_path = Path(csv_path).resolve()
        self.output_dir = output_dir_for_csv(self.csv_path)
        log_path = self.logger.start(self.csv_path)
        self._diag(f"output_dir={self.output_dir}")
        self.log_message.emit("INFO", f"Log chi tiết VEO3: {log_path}")

    def record(self, level: str, message: str) -> None:
        """Cho trang VEO3 ghi thông báo (vd. kết quả đọc CSV) vào cùng file log."""
        self._log(level, message)

    def _log(self, level: str, message: str) -> None:
        self.logger.write(level, message)
        self.log_message.emit(level, message)

    def _diag(self, message: str) -> None:
        """Dòng kỹ thuật chỉ ghi file, không hiện trên giao diện."""
        self.logger.write("DIAG", message)

    def enqueue(
        self,
        jobs: list[VideoJob],
        settings: VideoSettings,
        tool_url: str,
        *,
        allow_resubmit: bool = False,
        probe_first: bool = False,
    ) -> int:
        """Thêm job vào hàng đợi và chạy nếu đang rảnh. Trả số job được thêm.

        allow_resubmit: người dùng đã xác nhận tạo lại (bỏ qua chặn trùng theo file/inflight).
        probe_first: khôi phục hàng đợi đang tạm nghỉ: video đầu tiên là video thử, thành công mới chạy tiếp.
        """
        if self.csv_path is None:
            return 0
        if not self.running:
            self.settings = settings.normalized()
            self.tool_url = tool_url
        added = 0
        self._diag(f"enqueue {len(jobs)} job: {[job.asset_id for job in jobs]} running={self.running}")
        busy_ids = {job.asset_id for job in self._queue + self._active}
        for job in jobs:
            if job.is_active or job in self._queue or job.asset_id in busy_ids:
                self._diag(f"bỏ qua {job.asset_id}: đang chạy hoặc đã trong hàng đợi")
                continue
            job.status = JOB_PENDING
            job.error = ""
            job.allow_resubmit = allow_resubmit
            self._queue.append(job)
            busy_ids.add(job.asset_id)
            self.job_changed.emit(job)
            added += 1
        if added and not self.running:
            # Đặt trước _begin: bridge sẵn sàng ngay thì video đầu được gửi ngay trong _begin.
            self._probe_pending = probe_first
            self._begin()
            if not self.running:
                self._probe_pending = False
        elif added:
            self._persist_queue()
            if not self._waiting_bridge:
                self._fill()
        return added

    def stop(self) -> None:
        if not self.running:
            return
        self.stopping = True
        self._diag(f"stop: queue={len(self._queue)} active={[j.asset_id for j in self._active]}")
        self._rest_timer.stop()
        self._probe_pending = False
        if self.cooling_down:
            self._set_cooldown(False, "")
        dropped, self._queue = self._queue, []
        self._persist_queue()
        for job in dropped:
            self.job_changed.emit(job)
        if self._active:
            self._log("INFO", f"Đã dừng gửi video mới. Đang chờ {len(self._active)} video đang tạo xong.")
        self._check_finished()

    def shutdown(self) -> None:
        """Đóng app: dừng như bấm Dừng nhưng giữ file hàng đợi để lần sau khôi phục."""
        self._persist_frozen = True
        self.stop()
        # App sắp thoát: nhả khóa CSV ngay để mở lại app không bị báo "cửa sổ khác đang chạy".
        if self._lock_held and self.csv_path is not None:
            try:
                release_run_lock(self.csv_path, self._lock_owner)
            except OSError as exc:
                self._diag(f"không xóa được khóa CSV: {exc!r}")
            self._lock_held = False

    def retry_now(self) -> None:
        """Người dùng bấm "Thử ngay" khi đang tạm nghỉ: thử 1 video luôn, không chờ hết giờ."""
        if self.cooling_down:
            self._start_probe("Thử ngay theo yêu cầu")

    @_guarded
    def _on_cooldown_elapsed(self) -> None:
        if self.cooling_down and not self.stopping:
            self._start_probe("Hết thời gian nghỉ")

    def _start_probe(self, why: str) -> None:
        """Thử 1 video, thành công mới chạy tiếp hàng đợi; bị từ chối lại thì nghỉ lần kế tiếp."""
        self._set_cooldown(False, "")
        self._anomaly_streak = 0
        self._next_submit_at = 0.0
        self._persist_queue()
        if not self._queue:
            self._check_finished()
            return
        self._probe_pending = True
        self._log("INFO", f"{why}: thử 1 video trước, thành công mới chạy tiếp hàng đợi.")
        self._waiting_bridge = True
        self.bridge.ensure_ready(self.tool_url, self._on_bridge_ready)

    def is_probe(self, job: VideoJob) -> bool:
        return job is self._probe_job

    def update_delay(self, delay_min: int, delay_max: int) -> None:
        """Đổi khoảng nghỉ khi đang chạy; áp dụng từ lần nghỉ kế tiếp."""
        low, high = sorted((max(0, int(delay_min)), max(0, int(delay_max))))
        if (low, high) == (self.settings.delay_min, self.settings.delay_max):
            return
        self.settings.delay_min, self.settings.delay_max = low, high
        if self.running:
            self._log("INFO", f"Đổi khoảng nghỉ giữa các video: {low}-{high}s (áp dụng từ lần nghỉ tới).")

    def active_count(self) -> int:
        return len(self._active)

    def queued_count(self) -> int:
        return len(self._queue)

    def is_queued(self, job: VideoJob) -> bool:
        return job in self._queue

    def on_bridge_reset(self, reason: str) -> None:
        """Trang tool bị tải lại/crash: job đang chạy trong tool đã mất, không tự gửi lại."""
        lost = list(self._active)
        self._diag(f"bridge reset: {reason}; active={[j.asset_id for j in lost]} overdue={[j.asset_id for j in self._overdue]}")
        self._overdue.clear()
        if not lost:
            return
        self._log("WARN", f"{reason}: {len(lost)} video đang tạo bị mất kết nối.")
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
        assert self.csv_path is not None
        try:
            ok, holder = acquire_run_lock(self.csv_path, self._lock_owner)
        except OSError as exc:
            ok, holder = True, {}
            self._diag(f"không ghi được khóa CSV (bỏ qua): {exc!r}")
        if not ok:
            message = (
                "CSV này đang được một cửa sổ app khác tạo video (pid "
                f"{holder.get('pid')}). Không gửi để tránh tạo trùng; đóng cửa sổ kia hoặc chờ nó xong."
            )
            self._log("ERROR", message)
            self.alert.emit("ERROR", message)
            dropped, self._queue = self._queue, []
            self._set_cooldown(False, "")
            for job in dropped:
                self.job_changed.emit(job)
            return
        self._lock_held = True
        self._persist_frozen = False
        self.running = True
        self.stopping = False
        self._next_submit_at = 0.0
        self._anomaly_streak = 0
        self.cooldown_attempt = 0
        self._probe_job = None
        self._list_error_since = 0.0
        self._waiting_bridge = True
        self._persist_queue()
        self.running_changed.emit(True)
        self._diag(f"settings={compact(vars(self.settings))} timeout={model_spec(self.settings.model).timeout_seconds}s tool_url={self.tool_url}")
        spec = model_spec(self.settings.model)
        self._log(
            "INFO",
            f"Bắt đầu tạo {len(self._queue)} video · {spec.display_name} · {self.settings.aspect_ratio} · "
            f"{self.settings.resolution} · {self.settings.duration}s · nghỉ {self.settings.delay_min}-{self.settings.delay_max}s.",
        )
        self.bridge.ensure_ready(self.tool_url, self._on_bridge_ready)

    @_guarded
    def _on_bridge_ready(self, ok: bool, message: str) -> None:
        self._waiting_bridge = False
        self._diag(f"bridge ready ok={ok} message={message!r}")
        if not ok:
            self._log("ERROR", f"Không dùng được YTS Bridge: {message}")
            self.alert.emit("ERROR", f"Không kết nối được YTS Bridge: {message}")
            dropped, self._queue = self._queue, []
            self._probe_pending = False
            self._set_cooldown(False, "")
            self._persist_queue()
            for job in dropped:
                self.job_changed.emit(job)
            self._check_finished()
            return
        self._log("INFO", message)
        if not self._poll_timer.isActive():
            self._poll_timer.start()
        self._fill()

    @_guarded
    def _fill(self) -> None:
        if self._waiting_bridge or self.cooling_down:
            return
        while not self.stopping and self._queue and len(self._active) < self.settings.concurrency:
            if self._probe_job is not None:
                break  # đang chờ kết quả video thử
            wait = self._next_submit_at - time.time()
            if wait > 0:
                if not self._rest_timer.isActive():
                    self._rest_timer.start(int(wait * 1000) + 50)
                break
            job = self._queue.pop(0)
            self._persist_queue()
            if self._skip_duplicate(job):
                continue
            self._submit(job)
        self._check_finished()

    def _skip_duplicate(self, job: VideoJob) -> bool:
        """Chặn gửi trùng: đã có file video, hoặc asset đã gửi lên Flow mà chưa rõ kết quả."""
        if job.allow_resubmit or self.csv_path is None:
            return False
        existing = video_path_for(self.csv_path, job.asset_id)
        if existing.is_file():
            job.status = JOB_DONE
            job.path = str(existing)
            self._diag(f"bỏ qua {job.asset_id}: đã có {existing}")
            self._log("INFO", f"{job.asset_id} đã có file {existing.name}, không gửi lại.")
            self.job_changed.emit(job)
            return True
        if job.asset_id in load_inflight(self.csv_path):
            self._diag(f"bỏ qua {job.asset_id}: còn trong file inflight")
            job.status = JOB_ERROR
            job.error = RESUBMIT_BLOCKED_MESSAGE
            self._log("WARN", f"{job.asset_id}: {RESUBMIT_BLOCKED_MESSAGE}")
            self.job_changed.emit(job)
            return True
        return False

    def _submit(self, job: VideoJob) -> None:
        now = time.time()
        job.allow_resubmit = False
        if self._probe_pending:
            self._probe_pending = False
            self._probe_job = job
            self._log("INFO", f"Gửi video thử {job.asset_id}; các video khác chờ kết quả.")
        job.status = JOB_GENERATING
        job.error = ""
        job.started_at = now
        job.finished_at = 0.0
        job.bridge_job_id = f"{job.asset_id}_{int(now * 1000)}"
        if job in self._overdue:
            self._overdue.remove(job)
        job.expected_seconds = model_spec(self.settings.model).expected_seconds
        job.label = self.settings.label()
        self._active.append(job)
        self._remember_inflight(job)
        self.job_changed.emit(job)
        self._log("INFO", f"Gửi {job.asset_id} lên Flow.")
        options = self.settings.generate_options(job.prompt)
        self._diag(f"startVideo {job.bridge_job_id} row={job.row_number} options={compact(options)}")
        self.bridge.start_video(job.bridge_job_id, options, lambda result, error, job=job: self._on_started(job, result, error))

    @_guarded
    def _on_started(self, job: VideoJob, result: dict[str, Any] | None, error: str) -> None:
        self._diag(f"startVideo {job.bridge_job_id} → error={error!r} result={compact(result)}")
        if job not in self._active or job.status != JOB_GENERATING:
            return
        if error or not result or not result.get("ok"):
            message = error or str((result or {}).get("message") or "startVideo không OK")
            # Chưa tạo được job trong tool nên không tốn credit, không cần giữ inflight.
            self._fail(job, f"Không gửi được: {message}", keep_inflight=False)
            self._fill()

    @_guarded
    def _poll(self) -> None:
        if self._lock_held and self.csv_path is not None:
            try:
                refresh_run_lock(self.csv_path, self._lock_owner)
            except OSError as exc:
                self._diag(f"không làm mới được khóa CSV: {exc!r}")
        if self._waiting_bridge:
            return
        if not self._overdue and not any(job.status == JOB_GENERATING for job in self._active):
            self._check_finished()
            return
        self.bridge.list_jobs(self._on_list)

    @_guarded
    def _on_list(self, result: dict[str, Any] | None, error: str) -> None:
        self._diag_list(result, error)
        if error or not result or not result.get("ok"):
            self._log("WARN", f"Không đọc được trạng thái job: {error or (result or {}).get('message')}")
            self._note_list_failure()
            return
        self._list_error_since = 0.0
        by_id = {item.get("jobId"): item for item in result.get("data") or [] if isinstance(item, dict)}
        now = time.time()
        self._check_overdue(by_id)
        timeout = model_spec(self.settings.model).timeout_seconds
        for job in [j for j in self._active if j.status == JOB_GENERATING]:
            item = by_id.get(job.bridge_job_id)
            if item is None:
                if now - job.started_at > MISSING_GRACE_SEC:
                    self._fail(job, LOST_JOB_MESSAGE, keep_inflight=True)
                continue
            status = item.get("status")
            if status == "running":
                if now - job.started_at > timeout:
                    minutes = round(timeout / 60)
                    self._fail(
                        job,
                        f"Quá thời gian ({minutes} phút). Flow vẫn có thể đang tạo; nếu xong trong lúc app còn chạy sẽ tự tải về.",
                        keep_inflight=True,
                    )
                    self._overdue.append(job)
                continue
            if status == "done":
                self._mark_generated(job, item)
                continue
            err = item.get("error") if isinstance(item.get("error"), dict) else {}
            raw = str(err.get("message") or "Flow báo lỗi")
            reason = classify_error(raw)
            self._log("ERROR", f"{job.asset_id}: {err.get('name') or 'Error'}: {raw}")
            self._fail(job, f"{reason} ({raw})", keep_inflight=False)
            if error_is_recoverable(reason) and self.features.auto_cooldown and not self.stopping:
                self._enter_cooldown(job, reason)
                continue
            if error_is_recoverable(reason):
                if self._try_recover(job, reason):
                    continue
                exhausted = self._auto_retries.get(job.asset_id, 0) >= MAX_AUTO_RETRY_PER_JOB
                if exhausted and self._anomaly_streak <= MAX_ANOMALY_STREAK:
                    # Riêng video này đã tạo lại đủ số lần (có thể prompt bị chặn): bỏ qua, chạy video khác.
                    self._log("WARN", f"{job.asset_id}: đã tạo lại {MAX_AUTO_RETRY_PER_JOB} lần vẫn lỗi, bỏ qua và chạy video tiếp theo.")
                    continue
            if error_halts_queue(reason) and self._queue and not self.stopping:
                self._log("WARN", f"{reason}: dừng gửi các video còn lại. Kiểm tra tài khoản Flow rồi bấm Bắt đầu tạo để chạy tiếp.")
                self.stop()
        self._download_next()
        self._fill()

    def _note_list_failure(self) -> None:
        """listJobs lỗi liên tục khi còn video đang tạo → mở lại tool (nếu bật tự kết nối lại)."""
        if not any(job.status == JOB_GENERATING for job in self._active):
            self._list_error_since = 0.0
            return
        now = time.time()
        if not self._list_error_since:
            self._list_error_since = now
            return
        if now - self._list_error_since < BRIDGE_UNRESPONSIVE_SEC:
            return
        self._list_error_since = 0.0
        reconnect = getattr(self.bridge, "reconnect", None)
        message = f"YTS Bridge không phản hồi quá {BRIDGE_UNRESPONSIVE_SEC}s"
        if not self.features.auto_reconnect or reconnect is None:
            self._diag(f"{message}; tự kết nối lại đang tắt")
            return
        self._log("WARN", f"{message}: mở lại tool. Video đang tạo sẽ được báo mất kết nối.")
        self.alert.emit("WARN", f"{message}, đang kết nối lại.")
        reconnect(message)

    def _enter_cooldown(self, job: VideoJob, reason: str) -> None:
        """Flow từ chối: dừng gửi, đưa video vừa lỗi về đầu hàng đợi, nghỉ tăng dần rồi tự thử 1 video."""
        job.status = JOB_PENDING
        job.error = ""
        if job not in self._queue:
            self._queue.insert(0, job)
        self._rest_timer.stop()
        self._probe_pending = False
        self.job_changed.emit(job)
        total = len(COOLDOWN_STEPS_MIN)
        if self.cooldown_attempt >= total:
            self._give_up_cooldown(reason)
            return
        minutes = COOLDOWN_STEPS_MIN[self.cooldown_attempt]
        self.cooldown_attempt += 1
        self.cooldown_until = time.time() + minutes * 60
        self._cooldown_timer.start(minutes * 60 * 1000)
        self._set_cooldown(True, reason)
        self._persist_queue()
        at = time.strftime("%H:%M", time.localtime(self.cooldown_until))
        self._log(
            "WARN",
            f"{reason}: tạm nghỉ {minutes} phút (lần {self.cooldown_attempt}/{total}), {at} tự thử 1 video; "
            "thành công thì chạy tiếp hàng đợi.",
        )

    def _give_up_cooldown(self, reason: str) -> None:
        """Nghỉ hết các lần vẫn bị từ chối: dừng, giữ file hàng đợi (cờ tạm nghỉ) để mở lại CSV khôi phục."""
        message = (
            f"{reason}: đã nghỉ {len(COOLDOWN_STEPS_MIN)} lần (~{sum(COOLDOWN_STEPS_MIN)} phút) Flow vẫn từ chối. "
            "Dừng hàng đợi; mở lại CSV để khôi phục khi Flow hoạt động lại."
        )
        self._set_cooldown(True, reason)
        self._persist_queue()
        self._persist_frozen = True
        self._log("ERROR", message)
        self.alert.emit("ERROR", message)
        self.stop()

    def _set_cooldown(self, waiting: bool, reason: str) -> None:
        if not waiting:
            self._cooldown_timer.stop()
            self.cooldown_until = 0.0
        if (waiting, reason) == (self.cooling_down, self.cooldown_reason):
            return
        self.cooling_down = waiting
        self.cooldown_reason = reason
        self._diag(f"tạm nghỉ={waiting} lý do={reason!r} lần={self.cooldown_attempt}")
        self.cooldown_changed.emit(waiting, reason)

    def _persist_queue(self) -> None:
        """Ghi hàng đợi chờ gửi để khôi phục nếu app bị đóng/crash (chỉ khi đang giữ khóa CSV)."""
        if not self.features.queue_persistence or self.csv_path is None or not self._lock_held or self._persist_frozen:
            return
        try:
            save_queue(
                self.csv_path, [job.asset_id for job in self._queue], self.settings, self.tool_url,
                cooling_down=self.cooling_down, reason=self.cooldown_reason,
            )
        except OSError as exc:
            self._diag(f"không ghi được file hàng đợi: {exc!r}")

    def _diag_list(self, result: dict[str, Any] | None, error: str) -> None:
        """Ghi listJobs khi trạng thái job đổi, và nhịp 60s cho job đang tạo (không ghi mỗi 5s)."""
        if error or not result or not result.get("ok"):
            self._diag(f"listJobs lỗi: error={error!r} result={compact(result)}")
            return
        items = [item for item in result.get("data") or [] if isinstance(item, dict)]
        for item in items:
            job_id = str(item.get("jobId") or "")
            status = str(item.get("status") or "")
            if self._seen_status.get(job_id) != status:
                self._seen_status[job_id] = status
                self._diag(f"listJobs {job_id}: {compact(item)}")
        now = time.time()
        if now - self._last_heartbeat >= 60:
            self._last_heartbeat = now
            running = [
                f"{job.asset_id}={int(now - job.started_at)}s"
                for job in self._active if job.status == JOB_GENERATING
            ]
            self._diag(f"heartbeat: tool có {len(items)} job; đang tạo {running}; overdue {[j.asset_id for j in self._overdue]}; queue {len(self._queue)}")

    def _try_recover(self, job: VideoJob, reason: str) -> bool:
        """Xóa cache (giữ cookie), mở lại tool, nghỉ lâu rồi tạo lại đúng video vừa lỗi."""
        if self.stopping or not hasattr(self.bridge, "clear_cache_and_reload"):
            return False
        self._anomaly_streak += 1
        used = self._auto_retries.get(job.asset_id, 0)
        if self._anomaly_streak > MAX_ANOMALY_STREAK or used >= MAX_AUTO_RETRY_PER_JOB:
            self._diag(f"không tự phục hồi nữa: streak={self._anomaly_streak} retry {job.asset_id}={used}")
            return False
        self._auto_retries[job.asset_id] = used + 1
        job.status = JOB_PENDING
        job.error = ""
        self._queue.insert(0, job)
        self.job_changed.emit(job)
        self._log(
            "WARN",
            f"{reason}: xóa cache trình duyệt (giữ đăng nhập), mở lại tool, nghỉ {ANOMALY_COOLDOWN_SEC}s rồi tạo lại "
            f"{job.asset_id} (lần {used + 1}/{MAX_AUTO_RETRY_PER_JOB}).",
        )
        self._waiting_bridge = True
        self.bridge.clear_cache_and_reload(self._on_recovered)
        return True

    @_guarded
    def _on_recovered(self, ok: bool, message: str) -> None:
        self._waiting_bridge = False
        self._diag(f"phục hồi bridge ok={ok} message={message!r}")
        if not ok:
            self._log("ERROR", f"Không mở lại được YTS Bridge sau khi xóa cache: {message}. Dừng hàng đợi.")
            self.stop()
            return
        self._next_submit_at = max(self._next_submit_at, time.time() + ANOMALY_COOLDOWN_SEC)
        self._fill()

    def _mark_generated(self, job: VideoJob, item: dict[str, Any]) -> None:
        job.status = JOB_DOWNLOADING
        job.error = ""
        job.media = {"mimeType": item.get("mimeType"), "mediaId": item.get("mediaId")}
        seconds = _seconds_between(item.get("startedAt"), item.get("finishedAt"))
        self._log("INFO", f"Flow tạo xong {job.asset_id}" + (f" sau {seconds}s." if seconds else "."))
        if job not in self._active:
            self._active.append(job)
        self._download_queue.append(job)
        self.job_changed.emit(job)

    def _check_overdue(self, by_id: dict[Any, dict[str, Any]]) -> None:
        """Job đã quá thời gian: xong muộn thì tải về như bình thường, lỗi/mất thì thôi theo dõi."""
        for job in list(self._overdue):
            item = by_id.get(job.bridge_job_id)
            # Người dùng đã bấm tạo lại (job đổi trạng thái/jobId) → bỏ kết quả muộn.
            if job.status != JOB_ERROR or item is None or item.get("status") == "error":
                self._overdue.remove(job)
                continue
            if item.get("status") == "done":
                self._overdue.remove(job)
                self._log("INFO", f"{job.asset_id} xong muộn sau khi báo quá thời gian, tải về.")
                self._mark_generated(job, item)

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

    @_guarded
    def _on_chunk(self, job: VideoJob, offset: int, result: dict[str, Any] | None, error: str) -> None:
        data = (result or {}).get("data") if isinstance((result or {}).get("data"), dict) else {}
        self._diag(
            f"readChunk {job.bridge_job_id} offset={offset} → error={error!r} ok={(result or {}).get('ok')} "
            f"code={(result or {}).get('code')} message={(result or {}).get('message')!r} "
            f"chunk={len(str(data.get('chunk') or ''))} total={data.get('total')}"
        )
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

    @_guarded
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
        self._diag(f"mp4 {job.asset_id}: bytes={len(payload)} info={compact(info)}")
        if not info.get("ok"):
            self._fail(job, "File video Flow trả về không hợp lệ", keep_inflight=True)
            self._after_download()
            return
        expected = expected_frame_size(self.settings.aspect_ratio, self.settings.resolution)
        if (info.get("width"), info.get("height")) != expected:
            self._log(
                "WARN",
                f"{job.asset_id}: kích thước {info.get('width')}×{info.get('height')} khác chuẩn {expected[0]}×{expected[1]}.",
            )
        assert self.csv_path is not None
        ext = MIME_EXT.get(str(job.media.get("mimeType") or ""), "mp4")
        out_path = video_path_for(self.csv_path, job.asset_id, ext)
        try:
            out_path.parent.mkdir(parents=True, exist_ok=True)
            tmp_path = out_path.with_name(out_path.name + ".part")
            tmp_path.write_bytes(payload)
            tmp_path.replace(out_path)
            self._diag(f"đã ghi {out_path}")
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
            self._diag(f"CSV dòng {job.row_number}: provider={OUTPUT_PROVIDER} path={job.path}")
        except (OSError, ValueError) as exc:
            self._log("WARN", f"Đã lưu {out_path.name} nhưng không ghi được CSV: {exc}")

        job.status = JOB_DONE
        job.finished_at = time.time()
        self._anomaly_streak = 0
        self.cooldown_attempt = 0
        if job is self._probe_job:
            self._probe_job = None
            self._log("SUCCESS", f"Video thử {job.asset_id} thành công, chạy tiếp hàng đợi.")
        self._active.remove(job)
        self._forget_inflight(job)
        self._schedule_rest()
        self.job_changed.emit(job)
        duration = float(info.get("duration") or 0)
        bitrate = f" · {len(payload) * 8 / duration / 1_000_000:.1f} Mbps" if duration else ""
        self._log(
            "SUCCESS",
            f"Xong {job.asset_id} · {info.get('width')}×{info.get('height')} · {info.get('duration')}s · "
            f"{round(len(payload) / 1_048_576, 1)} MB{bitrate}"
            + ("" if info.get("has_audio") else " · không có audio"),
        )
        self.bridge.release(
            job.bridge_job_id,
            lambda result, error, job_id=job.bridge_job_id: self._diag(f"release {job_id} → error={error!r} result={compact(result)}"),
        )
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
        elapsed = int(job.finished_at - job.started_at) if job.started_at else 0
        self._diag(f"fail {job.asset_id} bridge_job={job.bridge_job_id} sau {elapsed}s keep_inflight={keep_inflight}: {message}")
        if job in self._active:
            self._active.remove(job)
            self._schedule_rest()
        if job in self._download_queue:
            self._download_queue.remove(job)
        if job is self._probe_job:
            # Video thử chưa chứng minh được gì: video kế tiếp lại là video thử.
            self._probe_job = None
            self._probe_pending = not self.stopping
        if not keep_inflight:
            self._forget_inflight(job)
        self.job_changed.emit(job)
        self._log("ERROR", f"Lỗi {job.asset_id}: {message}")

    def _schedule_rest(self) -> None:
        """Sau mỗi video (xong hoặc lỗi) nghỉ ngẫu nhiên delay_min..delay_max giây rồi mới gửi video kế."""
        seconds = random.randint(self.settings.delay_min, self.settings.delay_max)
        self._next_submit_at = time.time() + seconds
        self._diag(f"nghỉ {seconds}s (khoảng {self.settings.delay_min}-{self.settings.delay_max}s), queue={len(self._queue)}")
        if seconds and self._queue and not self.stopping:
            self._log("INFO", f"Nghỉ {seconds}s trước video tiếp theo.")

    def _check_finished(self) -> None:
        if not self.running or self._waiting_bridge or self.cooling_down:
            return
        if self._active or self._downloading or self._download_queue:
            return
        if self._queue and not self.stopping:
            return
        self.running = False
        self.stopping = False
        self._probe_pending = False
        self._probe_job = None
        self._rest_timer.stop()
        self._poll_timer.stop()
        self._persist_queue()
        if self._lock_held and self.csv_path is not None:
            try:
                release_run_lock(self.csv_path, self._lock_owner)
            except OSError as exc:
                self._diag(f"không xóa được khóa CSV: {exc!r}")
        self._lock_held = False
        self._diag(f"kết thúc phiên: overdue còn theo dõi {[j.asset_id for j in self._overdue]}")
        self._log("INFO", "Đã dừng tạo video.")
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
        try:
            save_inflight(self.csv_path, inflight)
        except OSError as exc:
            self._diag(f"không ghi được file inflight: {exc!r}")

    def _forget_inflight(self, job: VideoJob) -> None:
        if self.csv_path is None:
            return
        inflight = load_inflight(self.csv_path)
        if inflight.pop(job.asset_id, None) is not None:
            try:
                save_inflight(self.csv_path, inflight)
            except OSError as exc:
                self._diag(f"không ghi được file inflight: {exc!r}")


def _seconds_between(start: Any, end: Any) -> int:
    try:
        return max(0, round((float(end) - float(start)) / 1000))
    except (TypeError, ValueError):
        return 0
