"""Điều phối tạo video bằng Muse, Meta AI hoặc cả hai song song trên cùng một CSV.

Cả hai runner dùng chung một hàng đợi: runner nào rảnh thì lấy batch kế (mỗi bên tự gửi `batch_size` prompt/tin).
Một bên hết hạn mức/không dùng được thì rút lui (`retired`), bên kia làm nốt; bên kia đã dừng vì tưởng hết việc
mà sau đó có prompt bị trả về hàng đợi (vd. Muse hết hạn mức giữa chừng) thì được chạy lại.

Có cùng giao diện với MuseRunner (signal, running/stopping, enqueue, stop...) để trang tạo video không cần
biết đang chạy mấy bên.
"""

from __future__ import annotations

import os
import uuid
from pathlib import Path

from PySide6.QtCore import QObject, QTimer, Signal

from features.generation.application.muse_runner import MuseRunner
from features.generation.domain.models import JOB_PENDING, VideoJob

MODE_MUSE = "muse"
MODE_META = "meta"
MODE_BOTH = "both"
MODES = (MODE_MUSE, MODE_BOTH, MODE_META)
MODE_LABELS = {
    MODE_MUSE: "Chỉ Muse",
    MODE_BOTH: "Muse + Meta AI (song song)",
    MODE_META: "Chỉ Meta AI",
}


class ChatVideoDispatcher(QObject):
    job_changed = Signal(object)
    log_message = Signal(str, str)
    running_changed = Signal(bool)
    alert = Signal(str, str)

    def __init__(self, muse: MuseRunner, meta: MuseRunner, queue: list[VideoJob], parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.muse = muse
        self.meta = meta
        self._queue = queue
        # Mặc định chỉ Muse: chạy đúng luồng cũ (runner Meta không được dùng).
        self.mode = MODE_MUSE
        self._running = False
        self._user_stopped = False
        for runner, other in ((muse, meta), (meta, muse)):
            runner.job_changed.connect(self.job_changed)
            runner.log_message.connect(self.log_message)
            runner.alert.connect(self.alert)
            runner.running_changed.connect(lambda running, r=runner: self._on_runner_changed(r, running))
            # Bên kia còn dùng được (đang ở chế độ song song và chưa rút lui): hết hạn mức thì chỉ rút lui.
            runner.peer_active = lambda other=other: self.mode == MODE_BOTH and not other.retired

    # ---------- giao diện giống MuseRunner ----------

    @property
    def running(self) -> bool:
        return self.muse.running or self.meta.running

    @property
    def stopping(self) -> bool:
        active = [r for r in self.runners() if r.running]
        return bool(active) and all(r.stopping for r in active)

    @property
    def batch_size(self) -> int:
        return self.muse.batch_size

    def runners(self) -> list[MuseRunner]:
        return {MODE_MUSE: [self.muse], MODE_META: [self.meta]}.get(self.mode, [self.muse, self.meta])

    def set_mode(self, mode: str) -> None:
        if mode in MODES and not self.running:
            self.mode = mode

    def set_batch_size(self, size: int) -> None:
        self.muse.set_batch_size(size)
        self.meta.set_batch_size(size)

    def set_project(self, csv_path: str | Path) -> None:
        self.muse.set_project(csv_path)
        # Chung một file log: dòng của Meta có tiền tố "metaai:" và tên Meta AI trong nội dung.
        self.meta.set_project(csv_path, start_log=False)

    def record(self, level: str, message: str) -> None:
        self.muse.record(level, message)

    def enqueue(self, jobs: list[VideoJob], *, allow_resubmit: bool = False) -> int:
        busy = {id(job) for runner in (self.muse, self.meta) for job in runner._batch}
        jobs = [job for job in jobs if id(job) not in busy]
        runners = self.runners()
        self._user_stopped = False
        added = runners[0].enqueue(jobs, allow_resubmit=allow_resubmit)
        for runner in runners[1:]:
            runner.retired = False
            runner.resume()
        if len(runners) > 1 and added:
            self.log_message.emit("INFO", "Chạy song song Muse + Meta AI: bên nào rảnh thì lấy batch kế; một bên hết hạn mức thì bên kia làm nốt.")
        self._sync_running()
        return added

    def stop(self) -> None:
        self._user_stopped = True
        for runner in (self.muse, self.meta):
            runner.stop()
        self._sync_running()

    def shutdown(self) -> None:
        self._user_stopped = True
        for runner in (self.muse, self.meta):
            runner.shutdown()

    def active_count(self) -> int:
        return self.muse.active_count() + self.meta.active_count()

    def queued_count(self) -> int:
        return len(self._queue)

    def is_queued(self, job: VideoJob) -> bool:
        return job in self._queue

    def provider_of(self, job: VideoJob) -> str:
        """Bên đang tạo job này ("" nếu không bên nào)."""
        for runner in (self.muse, self.meta):
            if job in runner._batch:
                return runner.spec.name
        return ""

    # ---------- nội bộ ----------

    def _on_runner_changed(self, runner: MuseRunner, running: bool) -> None:
        if not running and not self._user_stopped and self._queue:
            # Việc bị trả về hàng đợi sau khi bên kia đã dừng: cho bên kia (chưa rút lui) chạy tiếp.
            QTimer.singleShot(0, self._resume_idle)
        self._sync_running()

    def _resume_idle(self) -> None:
        if self._user_stopped or not self._queue:
            return
        resumed = [r.spec.name for r in self.runners() if r.resume()]
        if resumed:
            self.log_message.emit("INFO", f"Còn {len(self._queue)} prompt trong hàng đợi: {', '.join(resumed)} tạo tiếp.")
            self._sync_running()
            return
        if not self.running:
            # Không bên nào chạy tiếp được: trả các prompt còn lại về trạng thái chờ.
            dropped = self._queue[:]
            self._queue.clear()
            for job in dropped:
                job.status = JOB_PENDING
                self.job_changed.emit(job)
            self._sync_running()

    def _sync_running(self) -> None:
        running = self.running
        if running != self._running:
            self._running = running
            self.running_changed.emit(running)


def shared_lock_owner() -> str:
    return f"chatvideo-{os.getpid()}-{uuid.uuid4().hex[:8]}"
