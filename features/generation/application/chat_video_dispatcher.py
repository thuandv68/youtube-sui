"""Điều phối tạo video bằng Muse, Muse ×2/×3 (hai/ba tài khoản Muse), Meta AI hoặc Muse + Meta song song trên cùng CSV.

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
from features.generation.domain.models import JOB_ERROR, JOB_PENDING, VideoJob
from features.generation.project.csv_loader import video_path_for
from features.generation.project.job_store import load_chat_inflight, save_chat_inflight

MODE_MUSE = "muse"
MODE_MUSE2 = "muse2"
MODE_MUSE3 = "muse3"
MODE_META = "meta"
MODE_BOTH = "both"
MODES = (MODE_MUSE, MODE_MUSE2, MODE_MUSE3, MODE_BOTH, MODE_META)
# Chế độ hiện trên giao diện (Meta AI tạm ẩn: chưa dùng được).
UI_MODES = (MODE_MUSE, MODE_MUSE2, MODE_MUSE3)
MODE_LABELS = {
    MODE_MUSE: "Muse ×1",
    MODE_MUSE2: "Muse ×2 (2 tài khoản song song)",
    MODE_MUSE3: "Muse ×3 (3 tài khoản song song)",
    MODE_BOTH: "Muse + Meta AI (song song)",
    MODE_META: "Chỉ Meta AI",
}
# Chế độ nhiều luồng Muse → số luồng Muse.
MUSE_LANES = {MODE_MUSE2: 2, MODE_MUSE3: 3}
# Mỗi luồng sau khởi động lệch thêm chừng này (luồng 2: 8 s, luồng 3: 16 s): các trang không gửi tin/tải video cùng lúc.
SECOND_LANE_DELAY_MS = 8000
# Chạy xong cả danh sách mà còn video lỗi: tự tạo lại các video lỗi, tối đa chừng này vòng (lỗi có thể do tài khoản
# Muse trục trặc lúc tạo, sang tài khoản khác là được).
MAX_ERROR_ROUNDS = 2


class ChatVideoDispatcher(QObject):
    job_changed = Signal(object)
    log_message = Signal(str, str)
    running_changed = Signal(bool)
    alert = Signal(str, str)

    def __init__(
        self, muse: MuseRunner, meta: MuseRunner, queue: list[VideoJob], parent: QObject | None = None,
        *, muse2: MuseRunner | None = None, muse3: MuseRunner | None = None,
    ) -> None:
        super().__init__(parent)
        self.muse = muse
        self.muse2 = muse2
        self.muse3 = muse3
        self.meta = meta
        self._queue = queue
        # Mặc định chỉ Muse: chạy đúng luồng cũ (runner Meta không được dùng).
        self.mode = MODE_MUSE
        self._running = False
        self._user_stopped = False
        # Video của lượt chạy hiện tại (Bắt đầu tạo / Chạy lại) để cuối lượt tạo lại video lỗi; số vòng đã tạo lại.
        self._run_jobs: list[VideoJob] = []
        self._error_rounds = 0
        self._retrying = False
        # Một timer cho mỗi luồng sau luồng đầu (luồng i khởi động sau i × SECOND_LANE_DELAY_MS).
        self._stagger_timers: list[QTimer] = []
        for lane in (1, 2):
            timer = QTimer(self)
            timer.setSingleShot(True)
            timer.timeout.connect(lambda lane=lane: self._start_staggered(lane))
            self._stagger_timers.append(timer)
        for runner in self.all_runners():
            runner.job_changed.connect(self.job_changed)
            runner.log_message.connect(self.log_message)
            runner.alert.connect(self.alert)
            runner.running_changed.connect(lambda running, r=runner: self._on_runner_changed(r, running))
            # Còn luồng khác dùng được (đang chạy song song và chưa rút lui): hết hạn mức thì chỉ rút lui.
            runner.peer_active = lambda r=runner: r in self.runners() and any(o is not r and not o.retired for o in self.runners())
            runner.lane_count = self._lane_count

    def all_runners(self) -> list[MuseRunner]:
        return [r for r in (self.muse, self.muse2, self.muse3, self.meta) if r is not None]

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
        if self.mode in MUSE_LANES:
            lanes = [r for r in (self.muse, self.muse2, self.muse3) if r is not None]
            return lanes[: MUSE_LANES[self.mode]]
        return {MODE_MUSE: [self.muse], MODE_META: [self.meta]}.get(self.mode, [self.muse, self.meta])

    def max_muse_lanes(self) -> int:
        return len([r for r in (self.muse, self.muse2, self.muse3) if r is not None])

    def set_mode(self, mode: str) -> None:
        if mode not in MODES or self.running:
            return
        if mode in MUSE_LANES and MUSE_LANES[mode] > self.max_muse_lanes():
            mode = MODE_MUSE2 if self.max_muse_lanes() >= 2 else MODE_MUSE
        self.mode = mode
        # Nhiều luồng Muse: log ghi "Muse 1"/"Muse 2"/"Muse 3" để biết luồng nào.
        self.muse.spec = replace(MUSE_SPEC, name="Muse 1") if mode in MUSE_LANES else MUSE_SPEC

    def set_batch_size(self, size: int) -> None:
        for runner in self.all_runners():
            runner.set_batch_size(size)

    def set_project(self, csv_path: str | Path) -> None:
        self.muse.set_project(csv_path)
        # Chung một file log: dòng của luồng khác có tiền tố riêng ("metaai:", "muse2:", "muse3:") và tên trong nội dung.
        for runner in self.all_runners()[1:]:
            runner.set_project(csv_path, start_log=False)

    def record(self, level: str, message: str) -> None:
        self.muse.record(level, message)

    def diag(self, message: str) -> None:
        """Chỉ ghi vào log chi tiết (DIAG), không hiện trong Nhật ký."""
        self.muse._diag(message)

    def enqueue(self, jobs: list[VideoJob], *, allow_resubmit: bool = False) -> int:
        busy = {id(job) for runner in self.all_runners() for job in runner._batch + runner._recover_jobs}
        jobs = [job for job in jobs if id(job) not in busy]
        if not self.running and not self._retrying:
            # Lượt chạy mới do người dùng bấm: đếm lại vòng tạo lại video lỗi.
            self._run_jobs = []
            self._error_rounds = 0
            # Lần trước app tắt đột ngột khi còn batch đang chờ: lấy video từ đoạn chat cũ thay vì gửi lại.
            jobs = self._recover_inflight(jobs)
        known = {id(job) for job in self._run_jobs}
        self._run_jobs.extend(job for job in jobs if id(job) not in known)
        runners = self.runners()
        self._user_stopped = False
        first_running = runners[0].running
        added = runners[0].enqueue(jobs, allow_resubmit=allow_resubmit)
        for runner in runners[1:]:
            runner.retired = False
        if len(runners) > 1 and added:
            names = " + ".join(r.spec.name for r in runners)
            self.log_message.emit("INFO", f"Chạy song song {names}: luồng nào rảnh thì lấy batch kế; một luồng hết hạn mức thì các luồng còn lại làm nốt.")
        if len(runners) > 1:
            if first_running:
                for runner in runners[1:]:
                    runner.resume()
            else:
                # Luồng sau vào lệch vài giây (luồng đầu vừa mở trang, đọc hạn mức, gửi tin); mỗi luồng lệch thêm một nấc.
                for lane in range(1, len(runners)):
                    self._stagger_timers[lane - 1].start(SECOND_LANE_DELAY_MS * lane)
        self._sync_running()
        return added

    def _recover_inflight(self, jobs: list[VideoJob]) -> list[VideoJob]:
        """Giao batch còn chờ của lần chạy trước (app crash) cho luồng đang đăng nhập đúng tài khoản đã gửi batch đó.

        Đoạn chat Muse thuộc riêng một tài khoản, nên ghép theo tài khoản (luồng có thể đã đổi chỗ tài khoản);
        bản ghi không có tài khoản thì ghép theo tên luồng. Trả về các job còn lại cho hàng đợi thường.
        """
        csv_path = self.muse.csv_path
        if csv_path is None:
            return jobs
        try:
            records = load_chat_inflight(csv_path)
        except OSError:
            return jobs
        if not records:
            return jobs
        by_id = {job.asset_id: job for job in jobs}
        claimed: set[str] = set()
        for runner in self.runners():
            account = runner.account_id()
            for lane, record in list(records.items()):
                owner = str(record.get("account_id") or "")
                if (owner and owner != account) or (not owner and lane != runner.spec.name):
                    continue
                records.pop(lane)
                save_chat_inflight(csv_path, lane, None)
                mine = [
                    by_id[aid] for aid in (str(i) for i in record.get("ids") or [])
                    if aid in by_id and aid not in claimed and not video_path_for(csv_path, aid).is_file()
                ]
                if not mine or not str(record.get("chat_url") or ""):
                    continue
                claimed.update(job.asset_id for job in mine)
                runner.recover(record, mine)
                break
        for lane, record in records.items():
            self.diag(f"batch chờ của {lane} (tài khoản {record.get('account_id')}) không luồng nào đang dùng tài khoản đó: bỏ qua")
        return [job for job in jobs if job.asset_id not in claimed]

    def _start_staggered(self, lane: int) -> None:
        if self._user_stopped:
            return
        runners = self.runners()
        if lane < len(runners):
            runners[lane].resume()
        self._sync_running()

    def stop(self) -> None:
        self._user_stopped = True
        for timer in self._stagger_timers:
            timer.stop()
        for runner in self.all_runners():
            runner.stop()
        self._sync_running()

    def shutdown(self) -> None:
        self._user_stopped = True
        for timer in self._stagger_timers:
            timer.stop()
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
            if not running:
                QTimer.singleShot(0, self._retry_error_round)

    def _retry_error_round(self) -> None:
        """Hết lượt (không phải do người dùng Dừng, không còn video chờ vì hết tài khoản): tạo lại các video lỗi."""
        if self.running or self._user_stopped or self._error_rounds >= MAX_ERROR_ROUNDS:
            return
        if any(job.status == JOB_PENDING for job in self._run_jobs):
            # Dừng giữa chừng (vd. hết tài khoản dùng được): chưa phải hết lượt, không tạo lại.
            return
        errors = [job for job in self._run_jobs if job.status == JOB_ERROR]
        if not errors:
            return
        self._error_rounds += 1
        ids = ", ".join(job.asset_id for job in errors[:12]) + (" ..." if len(errors) > 12 else "")
        self.log_message.emit(
            "INFO",
            f"Xong một lượt, còn {len(errors)} video lỗi: tạo lại lần {self._error_rounds}/{MAX_ERROR_ROUNDS} ({ids}).",
        )
        self._retrying = True
        try:
            self.enqueue(errors, allow_resubmit=True)
        finally:
            self._retrying = False


def shared_lock_owner() -> str:
    return f"chatvideo-{os.getpid()}-{uuid.uuid4().hex[:8]}"
