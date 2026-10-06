"""Adapter VideoBackend dựa trên provider workflow tương thích Google Flow.

Job được ghi nhận ngay khi gửi (đang lấy token/gọi API vẫn báo `running`), nên runner không báo mất job
khi bước tạo chậm. Sau khi API trả mediaId, poll/tải về đi qua HTTP tới API của người dùng, không cần
WebSocket: extension mất kết nối không làm mất các job đã gửi. Job bị runner bỏ (release) hoặc bị
`reconnect` thì xóa khỏi backend để không bị poll mãi.
"""

from __future__ import annotations

import base64
import threading
import time
import tempfile
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from PySide6.QtCore import QObject, QTimer, Signal, Slot

from features.generation.application.video_backend import (
    BACKEND_ERROR,
    BACKEND_LOADING,
    BACKEND_NOT_LOGGED_IN,
    BACKEND_READY,
    ResultCallback,
    ReadyCallback,
)
from providers.google_flow.extension_websocket_service import FlowExtensionWebSocketService
from providers.google_flow.video_workflow import GoogleFlowVideoWorkflow, VideoGenerationRequest


def _text(value: object) -> str:
    return value.strip() if isinstance(value, str) else ""


MODEL_KEYS = {"Veo 3.1 - Lite": "veo_3_1_t2v_lite"}
ASPECT_RATIO_KEYS = {"9:16": 1, "16:9": 2}
# Tải video lỗi liên tiếp quá số lần này thì báo job lỗi (thay vì làm hỏng mọi lần poll).
DOWNLOAD_ATTEMPTS = 3


@dataclass
class _BackendJob:
    job_id: str
    project_id: str
    started_at: int
    media_id: str = ""
    task_id: str = ""
    # Trạng thái theo contract của VideoRunner: running / done / error.
    status: str = "running"
    status_code: int | None = None
    finished_at: int = 0
    base64_data: str = ""
    error_message: str = ""
    download_failures: int = 0

    @property
    def submitted(self) -> bool:
        """API đã nhận job (có mediaId) → có thể poll."""
        return bool(self.media_id)

    def as_dict(self) -> dict[str, Any]:
        item: dict[str, Any] = {
            "jobId": self.job_id,
            "kind": "video",
            "status": self.status,
            "startedAt": self.started_at,
            "mediaId": self.media_id,
            "taskId": self.task_id,
            "statusCode": self.status_code,
            "mimeType": "video/mp4",
        }
        if self.finished_at:
            item["finishedAt"] = self.finished_at
        if self.status == "error":
            item["error"] = {"name": "FlowError", "message": self.error_message}
        return item


class GoogleFlowVideoBackend(QObject):
    """Chuyển các thao tác của provider sang contract start/list/read/release của VideoRunner."""

    state_changed = Signal(str, str)
    jobs_lost = Signal(str)
    diag = Signal(str)
    _result_ready = Signal(object, object, str)
    _ready_ready = Signal(object, bool, str)
    # Log từ worker thread được chuyển về thread UI trước khi phát `diag`.
    _diag_queued = Signal(str)

    def __init__(
        self,
        workflow: GoogleFlowVideoWorkflow,
        websocket_service: FlowExtensionWebSocketService,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self.workflow = workflow
        self.websocket_service = websocket_service
        self.state = BACKEND_LOADING
        self.message = "Đang chờ extension và project video..."
        self._extension_connected = False
        self._project_id = ""
        self._jobs: dict[str, _BackendJob] = {}
        self._jobs_lock = threading.RLock()
        # Đang có một lượt poll/tải chạy: lượt poll mới chỉ trả ảnh chụp trạng thái, không gọi API lại.
        self._poll_busy = False
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="flow-video-backend")
        self._result_ready.connect(self._deliver_result)
        self._ready_ready.connect(self._deliver_ready)
        self._diag_queued.connect(self._emit_diag)
        workflow.on_event = self._log
        websocket_service.client_connection_changed.connect(self._on_client_connection_changed)
        websocket_service.message_received.connect(self._on_extension_message)
        websocket_service.listening_changed.connect(self._on_server_state)
        self._log(
            f"API base_url={workflow.base_url} path={workflow.batchexecute_path} "
            f"asset_hosts={sorted(workflow.asset_allowed_hosts)}"
        )
        QTimer.singleShot(0, self._refresh_state)

    @property
    def can_generate(self) -> bool:
        return self.state == BACKEND_READY

    def _log(self, message: str) -> None:
        """Ghi dòng kỹ thuật vào log VEO3; gọi được từ mọi thread."""
        self._diag_queued.emit(message)

    @Slot(str)
    def _emit_diag(self, message: str) -> None:
        self.diag.emit(message)

    def _set_state(self, state: str, message: str) -> None:
        if (state, message) == (self.state, self.message):
            return
        self.state, self.message = state, message
        self._log(f"trạng thái backend: {state} · {message}")
        self.state_changed.emit(state, message)

    def _refresh_state(self) -> None:
        if not self._extension_connected:
            self._set_state(BACKEND_LOADING, "Đang chờ extension kết nối WebSocket...")
        elif not self._project_id:
            self._set_state(BACKEND_NOT_LOGGED_IN, "Extension chưa mở một project video.")
        else:
            self._set_state(BACKEND_READY, f"Extension sẵn sàng · project {self._project_id}")

    def _on_server_state(self, listening: bool, message: str) -> None:
        self._log(f"WebSocket server listening={listening} {message}".rstrip())
        if not listening:
            self._set_state(BACKEND_ERROR, message or "Không mở được WebSocket server")

    def _on_client_connection_changed(self, connected: bool) -> None:
        self._extension_connected = connected
        if not connected:
            # Job đã có mediaId vẫn poll/tải qua API được; chỉ job đang chờ token sẽ tự lỗi.
            with self._jobs_lock:
                submitted = sum(1 for job in self._jobs.values() if job.status == "running" and job.submitted)
                waiting = sum(1 for job in self._jobs.values() if job.status == "running" and not job.submitted)
            self._log(
                f"extension mất kết nối WebSocket; {submitted} job đã gửi vẫn theo dõi qua API, "
                f"{waiting} job đang chờ token"
            )
        else:
            self._log("extension đã kết nối WebSocket")
        self._refresh_state()

    def _on_extension_message(self, message: object) -> None:
        if not isinstance(message, dict):
            return
        message_type = message.get("type")
        if message_type == "auth":
            changed = self.workflow.update_auth(
                session_id=_text(message.get("session_id")),
                xsrf_token=_text(message.get("xsrf_token")),
                cookie=_text(message.get("cookie")),
            )
            if changed:
                self._log(f"auth từ extension: {self.workflow.auth_summary()}")
            return
        if message_type != "status":
            return
        previous = self._project_id
        if not message.get("labsProjectOpen"):
            self._project_id = ""
        else:
            project_url = message.get("labsTabUrl")
            self._project_id = self._project_id_from_url(project_url) if isinstance(project_url, str) else ""
        if self._project_id != previous:
            self._log(f"project từ extension: {previous or '-'} → {self._project_id or '-'}")
        self._refresh_state()

    @staticmethod
    def _project_id_from_url(url: str) -> str:
        parts = urlsplit(url)
        segments = [segment for segment in parts.path.split("/") if segment]
        try:
            project_index = segments.index("project")
        except ValueError:
            return ""
        return segments[project_index + 1] if project_index + 1 < len(segments) else ""

    def ensure_ready(self, callback: ReadyCallback) -> None:
        QTimer.singleShot(0, lambda: callback(self.can_generate, self.message))

    def start_video(self, job_id: str, options: dict[str, Any], callback: ResultCallback) -> None:
        if not self.can_generate:
            self._result_ready.emit(callback, None, self.message)
            return
        try:
            project_id = self._project_id
            model_name = str(options.get("modelDisplayName") or "")
            if model_name not in MODEL_KEYS:
                raise ValueError(f"Model {model_name!r} chưa hỗ trợ; chỉ có {', '.join(MODEL_KEYS)}")
            model_key = MODEL_KEYS[model_name]
            if options.get("resolution") != "720p" or int(options.get("durationSeconds") or 0) != 8:
                raise ValueError("Veo 3.1 - Lite chỉ hỗ trợ 720p, 8 giây")
            aspect_ratio = ASPECT_RATIO_KEYS[str(options.get("aspectRatio") or "16:9")]
            request = VideoGenerationRequest(
                prompt=str(options.get("prompt") or ""),
                project_id=project_id,
                model_key=model_key,
                aspect_ratio=aspect_ratio,
                count=1,
            )
        except (KeyError, TypeError, ValueError) as error:
            self._result_ready.emit(callback, None, str(error))
            return

        with self._jobs_lock:
            if job_id in self._jobs:
                self._result_ready.emit(callback, None, f"job {job_id} đã tồn tại")
                return
            # Ghi nhận ngay: trong lúc chờ token/API, list_jobs vẫn báo job đang chạy.
            self._jobs[job_id] = _BackendJob(job_id=job_id, project_id=project_id, started_at=int(time.time() * 1000))
        self._log(f"start {job_id}: project={project_id} model={model_key} aspect={aspect_ratio}")
        future = self.workflow.create_video_from_extension(request, self.websocket_service)
        future.add_done_callback(lambda result_future: self._on_create_finished(job_id, callback, result_future))

    def _on_create_finished(self, job_id: str, callback: ResultCallback, future: Future) -> None:
        """Chạy trên worker thread khi bước lấy token + gọi API tạo video kết thúc."""
        try:
            result = future.result()
            if len(result.media_ids) != 1 or len(result.task_ids) != 1:
                raise ValueError("API phải trả đúng một mediaId/taskId cho mỗi job UI")
        except Exception as error:  # noqa: BLE001
            with self._jobs_lock:
                self._jobs.pop(job_id, None)
            self._log(f"start {job_id} thất bại: {error!r}")
            self._result_ready.emit(callback, None, str(error))
            return
        with self._jobs_lock:
            job = self._jobs.get(job_id)
            if job is not None:
                job.media_id = result.media_ids[0]
                job.task_id = result.task_ids[0]
                data = job.as_dict()
        if job is None:
            # Runner đã bỏ job (vd. bấm reconnect) trong lúc chờ API: video vẫn được tạo trên Flow.
            self._log(f"start {job_id}: API trả mediaId={result.media_ids[0]} nhưng job đã bị bỏ; không theo dõi")
            self._result_ready.emit(callback, None, "job đã bị hủy trước khi API trả về")
            return
        data["creditsLeft"] = result.credits_left
        self._log(f"start {job_id}: API nhận mediaId={job.media_id} taskId={job.task_id} còn {result.credits_left} credit")
        self._result_ready.emit(callback, {"ok": True, "code": "OK", "message": "đã nhận job video", "data": data}, "")

    def list_jobs(self, callback: ResultCallback) -> None:
        with self._jobs_lock:
            pending = [job for job in self._jobs.values() if job.status == "running" and job.submitted]
            busy = self._poll_busy
            if pending and not busy:
                self._poll_busy = True
        if busy or not pending:
            if busy:
                self._log("poll trước chưa xong, trả trạng thái đang có")
            self._result_ready.emit(callback, self._snapshot(), "")
            return
        self._submit_work(callback, lambda: self._list_jobs_work(pending))

    def _snapshot(self) -> dict[str, Any]:
        with self._jobs_lock:
            rows = [job.as_dict() for job in self._jobs.values()]
        return {"ok": True, "code": "OK", "message": "danh sách job video", "data": rows}

    def _list_jobs_work(self, jobs: list[_BackendJob]) -> dict[str, Any]:
        try:
            by_project: dict[str, list[_BackendJob]] = {}
            for job in jobs:
                by_project.setdefault(job.project_id, []).append(job)
            for project_id, project_jobs in by_project.items():
                progress = self.workflow.check_progress(project_id, tuple(job.media_id for job in project_jobs))
                by_media = {item.media_id: item for item in progress}
                for job in project_jobs:
                    self._apply_progress(job, by_media.get(job.media_id))
            return self._snapshot()
        finally:
            with self._jobs_lock:
                self._poll_busy = False

    def _apply_progress(self, job: _BackendJob, item: Any) -> None:
        with self._jobs_lock:
            if self._jobs.get(job.job_id) is not job:
                return  # đã release trong lúc poll
        status = item.status if item is not None else "missing"
        code = item.status_code if item is not None else None
        if code != job.status_code:
            self._log(f"poll {job.job_id} media={job.media_id}: {status} (mã {code})")
            job.status_code = code
        if status == "failed":
            self._finish(job, "error", f"API báo tạo video thất bại (mã trạng thái {code})")
            return
        if status != "completed":
            return
        try:
            with tempfile.TemporaryDirectory(prefix="flow-video-") as directory:
                target = self.workflow.download_video(job.project_id, job.media_id, Path(directory) / "video.mp4")
                video_bytes = target.read_bytes()
        except Exception as error:  # noqa: BLE001 - lỗi tải 1 job không được làm hỏng cả lượt poll
            job.download_failures += 1
            self._log(f"tải {job.job_id} lỗi lần {job.download_failures}/{DOWNLOAD_ATTEMPTS}: {error!r}")
            if job.download_failures >= DOWNLOAD_ATTEMPTS:
                self._finish(job, "error", f"Video đã tạo xong nhưng không tải được: {error}")
            return
        with self._jobs_lock:
            if self._jobs.get(job.job_id) is job:
                job.base64_data = base64.b64encode(video_bytes).decode("ascii")
        self._finish(job, "done", "")
        self._log(f"{job.job_id} sẵn sàng: {len(video_bytes)} byte")

    def _finish(self, job: _BackendJob, status: str, error_message: str) -> None:
        with self._jobs_lock:
            job.status = status
            job.error_message = error_message
            job.finished_at = int(time.time() * 1000)
        if error_message:
            self._log(f"{job.job_id} lỗi: {error_message}")

    def read_chunk(self, job_id: str, offset: int, length: int, callback: ResultCallback) -> None:
        with self._jobs_lock:
            job = self._jobs.get(job_id)
            data = job.base64_data if job else ""
        if not data:
            self._log(f"readChunk {job_id}: chưa có dữ liệu")
            self._result_ready.emit(callback, {"ok": False, "code": "NOT_READY", "message": "dữ liệu video chưa sẵn sàng"}, "")
            return
        offset = max(0, int(offset))
        length = max(0, int(length))
        chunk = data[offset:offset + length]
        result = {
            "ok": True,
            "code": "OK",
            "message": "chunk video",
            "data": {"chunk": chunk, "offset": offset, "total": len(data)},
        }
        self._result_ready.emit(callback, result, "")

    def release(self, job_id: str, callback: ResultCallback) -> None:
        with self._jobs_lock:
            job = self._jobs.pop(job_id, None)
        if job is not None:
            self._log(f"release {job_id} (trạng thái {job.status}); còn {len(self._jobs)} job")
        self._result_ready.emit(callback, {"ok": True, "code": "OK", "message": "released"}, "")

    def _submit_work(self, callback: ResultCallback, operation) -> None:
        future = self._executor.submit(operation)

        def finished(result_future: Future) -> None:
            try:
                result = result_future.result()
                self._result_ready.emit(callback, result, "")
            except Exception as error:  # noqa: BLE001
                self._log(f"poll lỗi: {error!r}")
                self._result_ready.emit(callback, None, str(error))

        future.add_done_callback(finished)

    @Slot(object, object, str)
    def _deliver_result(self, callback: ResultCallback, result: object, error: str) -> None:
        callback(result, error)

    @Slot(object, bool, str)
    def _deliver_ready(self, callback: ReadyCallback, ok: bool, message: str) -> None:
        callback(ok, message)

    def reconnect(self, reason: str) -> None:
        """Runner yêu cầu khi poll lỗi liên tục: bỏ mọi job đang theo dõi, runner báo các job này mất kết nối."""
        with self._jobs_lock:
            dropped = list(self._jobs)
            self._jobs.clear()
        self._log(f"reconnect: {reason}; bỏ {len(dropped)} job {dropped}")
        self.jobs_lost.emit(reason)

    def shutdown(self) -> None:
        self._executor.shutdown(wait=False, cancel_futures=True)
