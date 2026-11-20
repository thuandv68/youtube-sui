"""Điều phối tạo video bằng Muse, Muse ×2 (hai tài khoản Muse), Meta AI hoặc Muse + Meta song song trên cùng CSV.

Mọi runner dùng chung một hàng đợi: runner nào rảnh thì lấy batch kế (mỗi bên tự gửi `batch_size` prompt/tin).
Một bên hết hạn mức/không dùng được thì rút lui (`retired`), bên kia làm nốt; bên kia đã dừng vì tưởng hết việc
mà sau đó có prompt bị trả về hàng đợi (vd. Muse hết hạn mức giữa chừng) thì được chạy lại.

Có cùng giao diện với MuseRunner (signal, running/stopping, enqueue, stop...) để trang tạo video không cần
biết đang chạy mấy bên.
"""

from __future__ import annotations

import os
import uuid
from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import QObject, QTimer, Signal

from features.generation.application.chat_video_spec import MUSE_SPEC
from features.generation.application.muse_runner import MuseRunner
from features.generation.domain.models import JOB_PENDING, VideoJob

MODE_MUSE = "muse"
MODE_MUSE2 = "muse2"
MODE_META = "meta"
MODE_BOTH = "both"
MODES = (MODE_MUSE, MODE_MUSE2, MODE_BOTH, MODE_META)
# Chế độ hiện trên giao diện (Meta AI tạm ẩn: chưa dùng được).
UI_MODES = (MODE_MUSE, MODE_MUSE2)
MODE_LABELS = {
    MODE_MUSE: "Muse ×1",
    MODE_MUSE2: "Muse ×2 (2 tài khoản song song)",
    MODE_BOTH: "Muse + Meta AI (song song)",
    MODE_META: "Chỉ Meta AI",
}
# Luồng thứ hai khởi động lệch chừng này: hai trang không gửi tin/tải video cùng lúc.
SECOND_LANE_DELAY_MS = 8000


class ChatVideoDispatcher(QObject):
    job_changed = Signal(object)
    log_message = Signal(str, str)
    running_changed = Signal(bool)
    alert = Signal(str, str)

    def __init__(
        self, muse: MuseRunner, meta: MuseRunner, queue: list[VideoJob], parent: QObject | None = None,
        *, muse2: MuseRunner | None = None,
    ) -> None:
        super().__init__(parent)
        self.muse = muse
        self.muse2 = muse2
        self.meta = meta
        self._queue = queue
        # Mặc định chỉ Muse: chạy đúng luồng cũ (runner Meta không được dùng).
        self.mode = MODE_MUSE
        self._running = False
        self._user_stopped = False
        self._stagger_timer = QTimer(self)
        self._stagger_timer.setSingleShot(True)
        self._stagger_timer.timeout.connect(self._start_staggered)
        for runner in self.all_runners():
            runner.job_changed.connect(self.job_changed)
            runner.log_message.connect(self.log_message)
            runner.alert.connect(self.alert)
            runner.running_changed.connect(lambda running, r=runner: self._on_runner_changed(r, running))
            # Còn luồng khác dùng được (đang chạy song song và chưa rút lui): hết hạn mức thì chỉ rút lui.
            runner.peer_active = lambda r=runner: r in self.runners() and any(o is not r and not o.retired for o in self.runners())
            runner.lane_count = self._lane_count

    def all_runners(self) -> list[MuseRunner]:
        return [r for r in (self.muse, self.muse2, self.meta) if r is not None]

    # ---------- giao diện giống MuseRunner ----------

    @property
    def running(self) -> bool:
        return any(r.running for r in self.all_runners())

    @property
    def stopping(self) -> bool:
        active = [r for r in self.runners() if r.running]
        return bool(active) and all(r.stopping for r in active)

    @property
    def batch_size(self) -> int:
        return self.muse.batch_size

    def runners(self) -> list[MuseRunner]:
        if self.mode == MODE_MUSE2 and self.muse2 is not None:
            return [self.muse, self.muse2]
        return {MODE_MUSE: [self.muse], MODE_META: [self.meta], MODE_MUSE2: [self.muse]}.get(self.mode, [self.muse, self.meta])

    def set_mode(self, mode: str) -> None:
        if mode not in MODES or self.running:
            return
        if mode == MODE_MUSE2 and self.muse2 is None:
            mode = MODE_MUSE
        self.mode = mode
        # Hai luồng Muse: log ghi "Muse 1"/"Muse 2" để biết luồng nào.
        self.muse.spec = replace(MUSE_SPEC, name="Muse 1") if mode == MODE_MUSE2 else MUSE_SPEC

    def set_batch_size(self, size: int) -> None:
        for runner in self.all_runners():
            runner.set_batch_size(size)

    def set_project(self, csv_path: str | Path) -> None:
        self.muse.set_project(csv_path)
        # Chung một file log: dòng của luồng khác có tiền tố riêng ("metaai:", "muse2:") và tên trong nội dung.
        for runner in self.all_runners()[1:]:
            runner.set_project(csv_path, start_log=False)

    def record(self, level: str, message: str) -> None:
        self.muse.record(level, message)

    def diag(self, message: str) -> None:
        """Chỉ ghi vào log chi tiết (DIAG), không hiện trong Nhật ký."""
        self.muse._diag(message)

    def enqueue(self, jobs: list[VideoJob], *, allow_resubmit: bool = False) -> int:
        busy = {id(job) for runner in self.all_runners() for job in runner._batch}
        jobs = [job for job in jobs if id(job) not in busy]
        runners = self.runners()
        self._user_stopped = False
        first_running = runners[0].running
        added = runners[0].enqueue(jobs, allow_resubmit=allow_resubmit)
        for runner in runners[1:]:
            runner.retired = False
        if len(runners) > 1 and added:
            names = " + ".join(r.spec.name for r in runners)
            self.log_message.emit("INFO", f"Chạy song song {names}: luồng nào rảnh thì lấy batch kế; một luồng hết hạn mức thì luồng kia làm nốt.")
        if len(runners) > 1:
            if first_running:
                for runner in runners[1:]:
                    runner.resume()
            else:
                # Luồng sau vào lệch vài giây (luồng đầu vừa mở trang, đọc hạn mức, gửi tin).
                self._stagger_timer.start(SECOND_LANE_DELAY_MS)
        self._sync_running()
        return added

    def _start_staggered(self) -> None:
        if self._user_stopped:
            return
        for runner in self.runners()[1:]:
            runner.resume()
        self._sync_running()

    def stop(self) -> None:
        self._user_stopped = True
        self._stagger_timer.stop()
        for runner in self.all_runners():
            runner.stop()
        self._sync_running()

    def shutdown(self) -> None:
        self._user_stopped = True
        self._stagger_timer.stop()
        for runner in self.all_runners():
            runner.shutdown()

    def active_count(self) -> int:
        return sum(r.active_count() for r in self.all_runners())

    def queued_count(self) -> int:
        return len(self._queue)

    def is_queued(self, job: VideoJob) -> bool:
        return job in self._queue

    def provider_of(self, job: VideoJob) -> str:
        """Bên đang tạo job này ("" nếu không bên nào)."""
        for runner in self.all_runners():
            if job in runner._batch:
                return runner.spec.name
        return ""

    # ---------- nội bộ ----------

    def _lane_count(self) -> int:
        """Số luồng đang cùng lấy việc (đang chạy, chưa rút lui, chưa dừng)."""
        return max(1, sum(1 for r in self.runners() if r.running and not r.retired and not r.stopping))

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
