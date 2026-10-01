"""Adapter VideoBackend dựa trên provider workflow tương thích Google Flow."""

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


MODEL_KEYS = {"Veo 3.1 - Lite": "veo_3_1_t2v_lite"}
ASPECT_RATIO_KEYS = {"9:16": 1, "16:9": 2}


@dataclass
class _BackendJob:
    job_id: str
    project_id: str
    media_id: str
    task_id: str
    started_at: int
    status: str = "running"
    finished_at: int = 0
    base64_data: str = ""

    def as_dict(self) -> dict[str, Any]:
        item: dict[str, Any] = {
            "jobId": self.job_id,
            "kind": "video",
            "status": self.status,
            "startedAt": self.started_at,
            "mediaId": self.media_id,
            "taskId": self.task_id,
            "mimeType": "video/mp4",
        }
        if self.finished_at:
            item["finishedAt"] = self.finished_at
        return item


class GoogleFlowVideoBackend(QObject):
    """Chuyển các thao tác của provider sang contract start/list/read/release của VideoRunner."""

    state_changed = Signal(str, str)
    jobs_lost = Signal(str)
    diag = Signal(str)
    _result_ready = Signal(object, object, str)
    _ready_ready = Signal(object, bool, str)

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
        self._executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="flow-video-backend")
        self._result_ready.connect(self._deliver_result)
        self._ready_ready.connect(self._deliver_ready)
        websocket_service.client_connection_changed.connect(self._on_client_connection_changed)
        websocket_service.message_received.connect(self._on_extension_message)
        websocket_service.listening_changed.connect(self._on_server_state)
        QTimer.singleShot(0, self._refresh_state)

    @property
    def can_generate(self) -> bool:
        return self.state == BACKEND_READY

    def _set_state(self, state: str, message: str) -> None:
        if (state, message) == (self.state, self.message):
            return
        self.state, self.message = state, message
        self.state_changed.emit(state, message)

    def _refresh_state(self) -> None:
        if not self._extension_connected:
            self._set_state(BACKEND_LOADING, "Đang chờ extension kết nối WebSocket...")
        elif not self._project_id:
            self._set_state(BACKEND_NOT_LOGGED_IN, "Extension chưa mở một project video.")
        else:
            self._set_state(BACKEND_READY, f"Extension sẵn sàng · project {self._project_id}")

    def _on_server_state(self, listening: bool, message: str) -> None:
        if not listening:
            self._set_state(BACKEND_ERROR, message or "Không mở được WebSocket server")

    def _on_client_connection_changed(self, connected: bool) -> None:
        self._extension_connected = connected
        if not connected:
            with self._jobs_lock:
                active = any(job.status == "running" for job in self._jobs.values())
            if active:
                self.jobs_lost.emit("WebSocket extension đã mất kết nối")
        self._refresh_state()

    def _on_extension_message(self, message: object) -> None:
        if not isinstance(message, dict) or message.get("type") != "status":
            return
        if not message.get("labsProjectOpen"):
            self._project_id = ""
            self._refresh_state()
            return
        project_url = message.get("labsTabUrl")
        self._project_id = self._project_id_from_url(project_url) if isinstance(project_url, str) else ""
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

        future = self.workflow.create_video_from_extension(request, self.websocket_service)
        future.add_done_callback(
            lambda result_future, project_id=project_id: self._on_create_finished(
                job_id, project_id, callback, result_future
            )
        )

    def _on_create_finished(
        self,
        job_id: str,
        project_id: str,
        callback: ResultCallback,
        future: Future,
    ) -> None:
        try:
            result = future.result()
            if len(result.media_ids) != 1 or len(result.task_ids) != 1:
                raise ValueError("API phải trả đúng một mediaId/taskId cho mỗi job UI")
            job = _BackendJob(
                job_id=job_id,
                project_id=project_id,
                media_id=result.media_ids[0],
                task_id=result.task_ids[0],
                started_at=int(time.time() * 1000),
            )
            with self._jobs_lock:
                self._jobs[job_id] = job
            response = {"ok": True, "code": "OK", "message": "đã nhận job video", "data": job.as_dict()}
            self._result_ready.emit(callback, response, "")
        except Exception as error:
            self._result_ready.emit(callback, None, str(error))

    def list_jobs(self, callback: ResultCallback) -> None:
        with self._jobs_lock:
            jobs = [job for job in self._jobs.values() if job.status == "running"]
        if not jobs:
            self._result_ready.emit(callback, {"ok": True, "code": "OK", "message": "không có job đang chạy", "data": []}, "")
            return
        self._submit_work(callback, lambda: self._list_jobs_work(jobs))

    def _list_jobs_work(self, jobs: list[_BackendJob]) -> dict[str, Any]:
        projects = {job.project_id for job in jobs}
        if len(projects) != 1:
            raise ValueError("Một request poll không được trộn nhiều project ID")
        progress = self.workflow.check_progress(next(iter(projects)), tuple(job.media_id for job in jobs))
        by_media = {item.media_id: item for item in progress}
        for job in jobs:
            item = by_media.get(job.media_id)
            if item is None or item.status != "completed":
                continue
            with tempfile.TemporaryDirectory(prefix="flow-video-") as directory:
                target = self.workflow.download_video(job.project_id, job.media_id, Path(directory) / "video.mp4")
                video_bytes = target.read_bytes()
            with self._jobs_lock:
                current = self._jobs.get(job.job_id)
                if current is not None:
                    current.base64_data = base64.b64encode(video_bytes).decode("ascii")
                    current.status = "done"
                    current.finished_at = int(time.time() * 1000)
        with self._jobs_lock:
            rows = [job.as_dict() for job in self._jobs.values()]
        return {"ok": True, "code": "OK", "message": "danh sách job video", "data": rows}

    def read_chunk(self, job_id: str, offset: int, length: int, callback: ResultCallback) -> None:
        with self._jobs_lock:
            job = self._jobs.get(job_id)
            data = job.base64_data if job else ""
        if not data:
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
            self._jobs.pop(job_id, None)
        self._result_ready.emit(callback, {"ok": True, "code": "OK", "message": "released"}, "")

    def _submit_work(self, callback: ResultCallback, operation) -> None:
        future = self._executor.submit(operation)

        def finished(result_future: Future) -> None:
            try:
                result = result_future.result()
                self._result_ready.emit(callback, result, "")
            except Exception as error:
                self._result_ready.emit(callback, None, str(error))

        future.add_done_callback(finished)

    @Slot(object, object, str)
    def _deliver_result(self, callback: ResultCallback, result: object, error: str) -> None:
        callback(result, error)

    @Slot(object, bool, str)
    def _deliver_ready(self, callback: ReadyCallback, ok: bool, message: str) -> None:
        callback(ok, message)

    def reconnect(self, reason: str) -> None:
        self.diag.emit(f"Backend Google Flow yêu cầu kết nối lại: {reason}")
        self.jobs_lost.emit(reason)

    def shutdown(self) -> None:
        self._executor.shutdown(wait=False, cancel_futures=True)