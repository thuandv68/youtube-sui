"""Card kết quả tạo video VEO3 và bộ lấy thumbnail từ file video."""

from __future__ import annotations

import hashlib
import time
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QObject, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer, QVideoFrame, QVideoSink
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QProgressBar, QPushButton, QSizePolicy, QStackedLayout, QVBoxLayout, QWidget

from app.paths import user_data_dir
from features.generation.domain.models import (
    JOB_DONE,
    JOB_DOWNLOADING,
    JOB_ERROR,
    JOB_GENERATING,
    JOB_PENDING,
    VideoJob,
)

CARD_BG = "#111a2a"
CARD_BORDER = "#1d2a3d"
THUMB_BG = "#0b111c"


def thumbnail_cache_path(video_path: str) -> Path:
    path = Path(video_path)
    try:
        stamp = f"{path.resolve()}|{path.stat().st_mtime_ns}"
    except OSError:
        stamp = str(path)
    key = hashlib.sha1(stamp.lower().encode("utf-8")).hexdigest()[:20]
    folder = user_data_dir() / "veo3_thumbs"
    folder.mkdir(parents=True, exist_ok=True)
    return folder / f"{key}.jpg"


class FrameGrabber(QObject):
    """Lấy 1 khung hình (~1 giây) của video để làm thumbnail, xử lý lần lượt từng file."""

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._queue: list[tuple[str, Callable[[QImage, int], None]]] = []
        self._current: tuple[str, Callable[[QImage, int], None]] | None = None
        self._player = QMediaPlayer(self)
        self._audio = QAudioOutput(self)
        self._audio.setMuted(True)
        self._player.setAudioOutput(self._audio)
        self._sink = QVideoSink(self)
        self._player.setVideoSink(self._sink)
        self._sink.videoFrameChanged.connect(self._on_frame)
        self._player.errorOccurred.connect(lambda *_: self._finish(QImage()))
        self._timeout = QTimer(self)
        self._timeout.setSingleShot(True)
        self._timeout.setInterval(6000)
        self._timeout.timeout.connect(lambda: self._finish(QImage()))
        self._started_at = 0.0

    def request(self, video_path: str, callback: Callable[[QImage, int], None]) -> None:
        """callback(image, duration_ms); image rỗng nếu không đọc được."""
        cached = thumbnail_cache_path(video_path)
        if cached.is_file():
            image = QImage(str(cached))
            if not image.isNull():
                callback(image, 0)
                return
        self._queue.append((video_path, callback))
        if self._current is None:
            self._next()

    def _next(self) -> None:
        if not self._queue:
            self._current = None
            return
        self._current = self._queue.pop(0)
        self._started_at = time.monotonic()
        self._player.setSource(QUrl.fromLocalFile(self._current[0]))
        self._player.play()
        self._timeout.start()

    def _on_frame(self, frame: QVideoFrame) -> None:
        if self._current is None or not frame.isValid():
            return
        # Bỏ vài khung đầu (thường tối) nếu video đủ dài.
        if self._player.position() < 800 and time.monotonic() - self._started_at < 2.5:
            return
        self._finish(frame.toImage())

    def _finish(self, image: QImage) -> None:
        if self._current is None:
            return
        path, callback = self._current
        self._current = None
        self._timeout.stop()
        duration = self._player.duration()
        self._player.stop()
        self._player.setSource(QUrl())
        if not image.isNull():
            image = image.scaledToWidth(480, Qt.TransformationMode.SmoothTransformation)
            image.save(str(thumbnail_cache_path(path)), "JPG", 85)
        callback(image, duration)
        QTimer.singleShot(0, self._next)


class VideoCard(QFrame):
    """Card 1 video: xem trước khi xong, % khi đang tạo, lý do + Tạo lại khi lỗi."""

    retry_requested = Signal(object)
    selection_changed = Signal(object, bool)
    open_requested = Signal(object)

    def __init__(self, job: VideoJob, grabber: FrameGrabber, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.job = job
        self._grabber = grabber
        self._selected = False
        self._thumb_path = ""
        self._pixmap: QPixmap | None = None
        self.setObjectName("VideoCard")
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._build()
        self.set_width(300)
        self.refresh()

    # ---------- dựng giao diện ----------

    def _build(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self.thumb_area = QWidget()
        self.thumb_area.setStyleSheet(f"background:{THUMB_BG}; border-top-left-radius:9px; border-top-right-radius:9px;")
        self.stack = QStackedLayout(self.thumb_area)

        # 0: xem trước video
        self.preview = QLabel()
        self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview.setStyleSheet("background:transparent; color:#6f7c91;")
        preview_wrap = QWidget()
        preview_layout = QVBoxLayout(preview_wrap)
        preview_layout.setContentsMargins(0, 0, 0, 0)
        preview_layout.addWidget(self.preview)
        self.duration_badge = QLabel("", self.preview)
        self.duration_badge.setStyleSheet("background:rgba(0,0,0,170); color:#ffffff; border-radius:4px; padding:1px 6px; font-size:11px;")
        self.duration_badge.hide()
        self.stack.addWidget(preview_wrap)

        # 1: đang tạo / đang tải
        busy = QWidget()
        busy_layout = QVBoxLayout(busy)
        busy_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        busy_layout.setSpacing(10)
        self.percent_label = QLabel("0%")
        self.percent_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.percent_label.setStyleSheet("background:transparent; color:#a78bfa; font-size:24px; font-weight:600;")
        busy_layout.addWidget(self.percent_label)
        self.busy_bar = QProgressBar()
        self.busy_bar.setRange(0, 100)
        self.busy_bar.setTextVisible(False)
        self.busy_bar.setFixedHeight(4)
        self.busy_bar.setFixedWidth(170)
        self.busy_bar.setStyleSheet("QProgressBar { background:#1f2b40; border:0; border-radius:2px; } QProgressBar::chunk { background:#8b5cf6; border-radius:2px; }")
        busy_layout.addWidget(self.busy_bar, 0, Qt.AlignmentFlag.AlignCenter)
        self.busy_text = QLabel("")
        self.busy_text.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.busy_text.setStyleSheet("background:transparent; color:#6f7c91; font-size:12px;")
        busy_layout.addWidget(self.busy_text)
        self.stack.addWidget(busy)

        # 2: lỗi
        err = QWidget()
        err_layout = QVBoxLayout(err)
        err_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        err_layout.setSpacing(8)
        title = QLabel("Không tạo được video")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        title.setStyleSheet("background:transparent; color:#f87171; font-size:13px;")
        err_layout.addWidget(title)
        self.error_text = QLabel("")
        self.error_text.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.error_text.setWordWrap(True)
        self.error_text.setStyleSheet("background:transparent; color:#6f7c91; font-size:12px; padding:0 18px;")
        err_layout.addWidget(self.error_text)
        self.retry_btn = QPushButton("↻  Tạo lại")
        self.retry_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.retry_btn.setStyleSheet(
            "QPushButton { background:#1d2a3d; border:1px solid #34445e; border-radius:7px; color:#f7f9ff; padding:6px 14px; font-weight:600; }"
            "QPushButton:hover { background:#26364e; }"
        )
        self.retry_btn.clicked.connect(lambda: self.retry_requested.emit(self.job))
        err_layout.addWidget(self.retry_btn, 0, Qt.AlignmentFlag.AlignCenter)
        self.stack.addWidget(err)

        layout.addWidget(self.thumb_area)

        footer = QHBoxLayout()
        footer.setContentsMargins(12, 9, 12, 10)
        footer.setSpacing(8)
        self.asset_label = QLabel(self.job.asset_id)
        self.asset_label.setStyleSheet("background:transparent; color:#f7f9ff; font-family:Consolas; font-size:12px; font-weight:700;")
        footer.addWidget(self.asset_label)
        self.meta_label = QLabel("")
        self.meta_label.setStyleSheet("background:transparent; color:#6f7c91; font-size:11px;")
        footer.addWidget(self.meta_label)
        footer.addStretch(1)
        self.check = QLabel("")
        self.check.setFixedSize(20, 20)
        self.check.setAlignment(Qt.AlignmentFlag.AlignCenter)
        footer.addWidget(self.check)
        layout.addLayout(footer)

    def set_width(self, width: int) -> None:
        width = max(220, int(width))
        thumb_height = int(width * 9 / 16)
        self.setFixedWidth(width)
        self.thumb_area.setFixedHeight(thumb_height)
        self.setFixedHeight(thumb_height + 40)
        self._paint_preview()

    # ---------- trạng thái ----------

    def refresh(self, now: float | None = None) -> None:
        job = self.job
        now = now or time.time()
        self.meta_label.setText(job.label)
        self.setToolTip(job.prompt if job.status != JOB_ERROR else f"{job.error}\n\n{job.prompt}")
        if job.status == JOB_DONE:
            self.stack.setCurrentIndex(0)
            if job.path and job.path != self._thumb_path:
                self._thumb_path = job.path
                self._pixmap = None
                self.preview.setText("Đang tải xem trước...")
                self._grabber.request(job.path, self._on_thumbnail)
        elif job.status in {JOB_GENERATING, JOB_DOWNLOADING}:
            self.stack.setCurrentIndex(1)
            progress = job.progress(now)
            self.percent_label.setText(f"{progress}%")
            self.busy_bar.setValue(progress)
            if job.status == JOB_DOWNLOADING:
                self.busy_text.setText("Đang tải về")
            else:
                elapsed = int(max(0, now - job.started_at))
                self.busy_text.setText(f"Đang tạo · {elapsed // 60}:{elapsed % 60:02d}")
        elif job.status == JOB_PENDING:
            self.stack.setCurrentIndex(1)
            self.percent_label.setText("0%")
            self.busy_bar.setValue(0)
            self.busy_text.setText("Trong hàng đợi")
        elif job.status == JOB_ERROR:
            self.stack.setCurrentIndex(2)
            self.error_text.setText(_short_error(job.error))
        self._sync_style()

    def is_selectable(self) -> bool:
        return self.job.status == JOB_DONE

    def is_selected(self) -> bool:
        return self._selected and self.is_selectable()

    def set_selected(self, selected: bool, emit: bool = False) -> None:
        selected = bool(selected) and self.is_selectable()
        if selected == self._selected:
            return
        self._selected = selected
        self._sync_style()
        if emit:
            self.selection_changed.emit(self.job, selected)

    def _sync_style(self) -> None:
        border = "#8b5cf6" if self.is_selected() else CARD_BORDER
        self.setStyleSheet(f"QFrame#VideoCard {{ background:{CARD_BG}; border:1px solid {border}; border-radius:10px; }}")
        if not self.is_selectable():
            self.check.setText("")
            self.check.setStyleSheet("background:transparent; border:0;")
        elif self._selected:
            self.check.setText("✓")
            self.check.setStyleSheet("background:#6d42e8; border:1px solid #6d42e8; border-radius:5px; color:#ffffff; font-size:12px;")
        else:
            self.check.setText("")
            self.check.setStyleSheet("background:transparent; border:1px solid #34445e; border-radius:5px;")

    # ---------- thumbnail ----------

    def _on_thumbnail(self, image: QImage, duration_ms: int) -> None:
        if image.isNull():
            self.preview.setText("Không xem trước được")
            return
        self._pixmap = QPixmap.fromImage(image)
        seconds = self.job.media.get("duration") or (duration_ms / 1000 if duration_ms else 0)
        if seconds:
            total = int(round(float(seconds)))
            self.duration_badge.setText(f"{total // 60}:{total % 60:02d}")
            self.duration_badge.show()
        self._paint_preview()

    def _paint_preview(self) -> None:
        if self._pixmap is None or self._pixmap.isNull():
            return
        size = self.thumb_area.size()
        scaled = self._pixmap.scaled(size, Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation)
        x = max(0, (scaled.width() - size.width()) // 2)
        y = max(0, (scaled.height() - size.height()) // 2)
        self.preview.setPixmap(scaled.copy(x, y, size.width(), size.height()))
        self.duration_badge.adjustSize()
        self.duration_badge.move(size.width() - self.duration_badge.width() - 8, size.height() - self.duration_badge.height() - 8)

    # ---------- chuột ----------

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and self.is_selectable():
            self.set_selected(not self._selected, emit=True)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802
        if self.job.status == JOB_DONE and self.job.path:
            # Lần nhấn đầu của double-click đã đảo chọn; đảo lại để double-click chỉ mở video.
            self.set_selected(not self._selected, emit=True)
            self.open_requested.emit(self.job)
            event.accept()
            return
        super().mouseDoubleClickEvent(event)


def _short_error(message: str) -> str:
    text = str(message or "").strip()
    head = text.split(" (", 1)[0]
    return head if len(head) <= 90 else head[:87] + "..."
