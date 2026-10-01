"""Widget card kết quả footage."""

from __future__ import annotations

import html
import math
import re
from pathlib import Path

from PySide6.QtCore import QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QIcon, QPainter, QPen, QPixmap
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkRequest
from PySide6.QtWidgets import QFrame, QGridLayout, QHBoxLayout, QLabel, QSizePolicy, QToolButton, QVBoxLayout, QWidget

from app.paths import assets_dir
from features.footage.domain.models import (
    CANDIDATE_DOWNLOADED,
    CANDIDATE_DOWNLOADING,
    CANDIDATE_DOWNLOAD_ERROR,
    CANDIDATE_REUSED,
    StockCandidate,
)

CARD_MIN_WIDTH = 220
CARD_MAX_WIDTH = 360
CARD_DEFAULT_WIDTH = 240
FOOTER_HEIGHT = 34


class SpinnerIndicator(QWidget):
    """Spinner động nhỏ hiển thị trạng thái tải ngay trong card."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._angle = 0
        self._timer = QTimer(self)
        self._timer.setInterval(80)
        self._timer.timeout.connect(self._tick)
        self.setFixedSize(20, 20)
        self.hide()

    def set_spinning(self, spinning: bool) -> None:
        if spinning:
            self.show()
            if not self._timer.isActive():
                self._timer.start()
            return
        self._timer.stop()
        self.hide()

    def _tick(self) -> None:
        self._angle = (self._angle + 30) % 360
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        del event
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        center = self.rect().center()
        radius = 7
        for index in range(8):
            alpha = 55 + index * 25
            color = QColor(34, 211, 238, min(alpha, 255))
            painter.setPen(QPen(color, 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            angle = math.radians(self._angle + index * 45)
            x1 = center.x() + math.cos(angle) * (radius - 2)
            y1 = center.y() + math.sin(angle) * (radius - 2)
            x2 = center.x() + math.cos(angle) * (radius + 3)
            y2 = center.y() + math.sin(angle) * (radius + 3)
            painter.drawLine(int(x1), int(y1), int(x2), int(y2))


class FootageCard(QFrame):
    """Card candidate footage/ảnh 16:9 dạng gọn."""

    retry_requested = Signal(object)
    selection_changed = Signal(object, bool)

    def __init__(self, candidate: StockCandidate, parent=None) -> None:
        super().__init__(parent)
        self.candidate = candidate
        self._selected_for_download = True
        self._thumbnail_pixmap: QPixmap | None = None
        self._thumbnail_url_queue: list[str] = []
        self._thumbnail_load_started = False
        self._network = QNetworkAccessManager(self)

        self.setObjectName("FootageCard")
        self._card_width = CARD_DEFAULT_WIDTH
        self._thumb_height = self._thumb_height_for_width(self._card_width)
        self.setFixedSize(self._card_width, self._height_for_width(self._card_width))
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip(self._tooltip_text())
        self._sync_selection_style()
        self._build()

    def _build(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(2, 2, 2, 2)
        layout.setSpacing(0)

        self.thumb_frame = QFrame()
        self.thumb_frame.setObjectName("FootageCardThumb")
        self.thumb_frame.setFixedSize(self._card_width, self._thumb_height)
        self.thumb_frame.setStyleSheet(
            "#FootageCardThumb { background:#0d1625; border:0; border-top-left-radius:7px; border-top-right-radius:7px; }"
        )
        thumb_stack = QGridLayout(self.thumb_frame)
        thumb_stack.setContentsMargins(0, 0, 0, 0)
        thumb_stack.setSpacing(0)

        self.thumb = QLabel("Đang tải thumbnail..." if self.candidate.thumbnail_url else "Không có thumbnail")
        self.thumb.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.thumb.setFixedSize(self._card_width, self._thumb_height)
        self.thumb.setStyleSheet("background:#0d1625; color:#718096; border:0; font-weight:700; font-size:11px;")
        thumb_stack.addWidget(self.thumb, 0, 0)

        self.photo_badge = QLabel("ẢNH")
        self.photo_badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.photo_badge.setStyleSheet(
            "background:rgba(69,36,122,210); color:#e9d5ff; border-radius:7px; padding:2px 7px; font-size:10px; font-weight:800;"
        )
        photo_badge_row = QHBoxLayout()
        photo_badge_row.setContentsMargins(8, 8, 0, 0)
        photo_badge_row.addWidget(self.photo_badge)
        photo_badge_row.addStretch(1)
        thumb_stack.addLayout(photo_badge_row, 0, 0, alignment=Qt.AlignmentFlag.AlignTop)

        self.video_overlay = self._build_video_overlay()
        thumb_stack.addWidget(self.video_overlay, 0, 0, alignment=Qt.AlignmentFlag.AlignBottom)
        layout.addWidget(self.thumb_frame)

        footer = QHBoxLayout()
        footer.setContentsMargins(10, 4, 8, 4)
        footer.setSpacing(6)

        self.asset_id_label = QLabel(self._asset_id_text())
        self.asset_id_label.setMinimumWidth(80)
        self.asset_id_label.setTextFormat(Qt.TextFormat.PlainText)
        self.asset_id_label.setToolTip(self._tooltip_text())
        self.asset_id_label.setStyleSheet(
            "background:transparent; color:#dbe7ff; border:0; font-family:Consolas, 'Cascadia Mono', monospace; font-size:12px; font-weight:800;"
        )
        footer.addWidget(self.asset_id_label, 1, Qt.AlignmentFlag.AlignVCenter)

        self.spinner = SpinnerIndicator()
        footer.addWidget(self.spinner, 0, Qt.AlignmentFlag.AlignVCenter)

        self.download_btn = self._make_icon_button("download.svg", "Tải asset")
        self.download_btn.clicked.connect(lambda: self.retry_requested.emit(self.candidate))
        footer.addWidget(self.download_btn, 0, Qt.AlignmentFlag.AlignVCenter)

        self.reload_btn = self._make_icon_button("refresh.svg", "Tìm lại candidate (sắp có)")
        self.reload_btn.setEnabled(False)
        footer.addWidget(self.reload_btn, 0, Qt.AlignmentFlag.AlignVCenter)

        layout.addLayout(footer)
        self._apply_card_geometry()

        self._sync_media_type()
        self._sync_download_icon()


    @staticmethod
    def _height_for_width(width: int) -> int:
        return round(width * 9 / 16)

    @staticmethod
    def _inner_width_for_width(width: int) -> int:
        return max(1, int(width) - 4)

    @classmethod
    def _thumb_height_for_width(cls, width: int) -> int:
        return max(54, cls._height_for_width(width) - FOOTER_HEIGHT - 4)

    def set_card_width(self, width: int) -> None:
        width = max(CARD_MIN_WIDTH, min(CARD_MAX_WIDTH, int(width)))
        if width == getattr(self, "_card_width", None):
            return
        self._card_width = width
        self._thumb_height = self._thumb_height_for_width(width)
        self._apply_card_geometry()
        if self._thumbnail_load_started:
            self._paint_thumbnail()

    def _apply_card_geometry(self) -> None:
        total_height = self._height_for_width(self._card_width)
        self.setFixedSize(self._card_width, total_height)
        inner_width = self._inner_width_for_width(self._card_width)
        self.thumb_frame.setFixedSize(inner_width, self._thumb_height)
        self.thumb.setFixedSize(inner_width, self._thumb_height)
    def _build_video_overlay(self) -> QFrame:
        overlay = QFrame()
        overlay.setObjectName("VideoOverlay")
        overlay.setFixedHeight(34)
        overlay.setStyleSheet(
            "#VideoOverlay { background:rgba(0,0,0,165); border:0; border-radius:0; }"
            "QLabel { background:transparent; border:0; color:#ffffff; font-size:12px; font-weight:700; }"
        )
        layout = QVBoxLayout(overlay)
        layout.setContentsMargins(9, 3, 9, 4)
        layout.setSpacing(3)

        control_row = QHBoxLayout()
        control_row.setContentsMargins(0, 0, 0, 0)
        control_row.setSpacing(7)

        play_icon = QLabel()
        play_icon.setPixmap(self._icon_pixmap("player-play.svg", QSize(14, 14)))
        play_icon.setFixedSize(15, 15)
        control_row.addWidget(play_icon, 0, Qt.AlignmentFlag.AlignVCenter)

        self.duration_label = QLabel(self._duration_text())
        self.duration_label.setFixedHeight(16)
        control_row.addWidget(self.duration_label, 0, Qt.AlignmentFlag.AlignVCenter)
        control_row.addStretch(1)

        volume_icon = QLabel()
        volume_icon.setPixmap(self._icon_pixmap("volume.svg", QSize(14, 14)))
        volume_icon.setFixedSize(15, 15)
        control_row.addWidget(volume_icon, 0, Qt.AlignmentFlag.AlignVCenter)

        menu_icon = QLabel()
        menu_icon.setPixmap(self._icon_pixmap("dots-vertical.svg", QSize(14, 14)))
        menu_icon.setFixedSize(15, 15)
        control_row.addWidget(menu_icon, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addLayout(control_row)

        progress = QFrame()
        progress.setFixedHeight(3)
        progress.setStyleSheet("background:rgba(255,255,255,180); border:0; border-radius:1px;")
        layout.addWidget(progress)
        return overlay

    def _make_icon_button(self, icon_name: str, tooltip: str) -> QToolButton:
        button = QToolButton()
        button.setIcon(QIcon(str(self._icon_path(icon_name))))
        button.setIconSize(QSize(15, 15))
        button.setFixedSize(26, 26)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.setToolTip(tooltip)
        button.setStyleSheet(self._button_style("#1f2a3a", "#34455f", "#dbeafe"))
        return button

    def is_selected_for_download(self) -> bool:
        return self._selected_for_download

    def set_selected_for_download(self, selected: bool, emit_signal: bool = False) -> None:
        selected = bool(selected)
        if self._selected_for_download == selected:
            return
        self._selected_for_download = selected
        self._sync_selection_style()
        if emit_signal:
            self.selection_changed.emit(self.candidate, selected)

    def update_candidate(self, candidate: StockCandidate) -> None:
        old_thumbnail_key = self._thumbnail_key()
        self.candidate = candidate
        self.setToolTip(self._tooltip_text())
        self.asset_id_label.setText(self._asset_id_text())
        self.asset_id_label.setToolTip(self._tooltip_text())
        self.duration_label.setText(self._duration_text())
        self._sync_media_type()
        if self._thumbnail_key() != old_thumbnail_key:
            self._thumbnail_pixmap = None
            self.thumb.setPixmap(QPixmap())
            self.thumb.setText("Đang tải thumbnail..." if candidate.thumbnail_url else "Không có thumbnail")
            self._thumbnail_load_started = False
            self.ensure_thumbnail_loaded()
        self._sync_download_icon()

    def set_retry_visible(self, visible: bool) -> None:
        del visible
        self._sync_download_icon()

    def _sync_selection_style(self) -> None:
        if self._selected_for_download:
            background = "#101b2d"
            border = "#38506c"
        else:
            background = "#0d1726"
            border = "#223247"
        self.setStyleSheet(
            f"""
            #FootageCard {{
                background: {background};
                border: 1px solid {border};
                border-radius: 8px;
            }}
            #FootageCard QLabel {{
                border: 0;
            }}
            """
        )

    def _sync_media_type(self) -> None:
        is_photo = self.candidate.item_type == "photos"
        self.photo_badge.setVisible(is_photo)
        self.video_overlay.setVisible(not is_photo)

    def _sync_download_icon(self) -> None:
        status = self.candidate.download_status
        has_url = bool(str(self.candidate.item_url or "").strip())
        self.spinner.set_spinning(status == CANDIDATE_DOWNLOADING)
        self.download_btn.setVisible(status != CANDIDATE_DOWNLOADING)
        self.download_btn.setEnabled(has_url and status != CANDIDATE_DOWNLOADING)

        if not has_url:
            self.download_btn.setIcon(QIcon(str(self._icon_path("download.svg"))))
            self.download_btn.setStyleSheet(self._button_style("#111827", "#26364d", "#718096"))
            return
        if status in {CANDIDATE_DOWNLOADED, CANDIDATE_REUSED}:
            self.download_btn.setIcon(QIcon(str(self._icon_path("check.svg"))))
            self.download_btn.setToolTip("Đã tải")
            self.download_btn.setStyleSheet(self._button_style("#063b26", "#22c55e", "#bbf7d0"))
        elif status == CANDIDATE_DOWNLOAD_ERROR:
            self.download_btn.setIcon(QIcon(str(self._icon_path("alert-circle.svg"))))
            self.download_btn.setToolTip("Tải lỗi - bấm để thử lại")
            self.download_btn.setStyleSheet(self._button_style("#3f1114", "#ef4444", "#fecaca"))
        else:
            self.download_btn.setIcon(QIcon(str(self._icon_path("download.svg"))))
            self.download_btn.setToolTip("Tải asset")
            self.download_btn.setStyleSheet(self._button_style("#101c2e", "#334155", "#e5edff"))

    @staticmethod
    def _button_style(background: str, border: str, color: str) -> str:
        return f"""
            QToolButton {{
                background:{background};
                border:1px solid {border};
                border-radius:6px;
                padding:0;
                color:{color};
            }}
            QToolButton:hover:enabled {{
                background:#17263c;
                border-color:#38bdf8;
            }}
            QToolButton:disabled {{
                background:#0e1726;
                border-color:#26364d;
                opacity:0.48;
            }}
        """

    def _asset_id_text(self) -> str:
        return str(self.candidate.asset_id or self.candidate.beat_id or self.candidate.candidate_id or "NO_ASSET").strip()

    def _tooltip_text(self) -> str:
        title = " ".join((self.candidate.title or "Không tiêu đề").split())
        return f"{self._asset_id_text()} - {title}"

    def _duration_text(self) -> str:
        value = self.candidate.duration or self.candidate.raw_metadata.get("duration") or ""
        formatted = self._format_duration(value)
        return f"0:00 / {formatted or '--:--'}"

    @staticmethod
    def _format_duration(value: object) -> str:
        text = str(value or "").strip()
        if not text:
            return ""
        if ":" in text:
            parts = [part.strip() for part in text.split(":") if part.strip()]
            if len(parts) == 2 and all(part.isdigit() for part in parts):
                return f"{int(parts[0])}:{int(parts[1]):02d}"
            if len(parts) == 3 and all(part.isdigit() for part in parts):
                hours, minutes, seconds = (int(part) for part in parts)
                return f"{hours}:{minutes:02d}:{seconds:02d}"
        match = re.search(r"\d+(?:\.\d+)?", text)
        if not match:
            return text
        seconds = int(round(float(match.group(0))))
        minutes, seconds = divmod(max(seconds, 0), 60)
        hours, minutes = divmod(minutes, 60)
        if hours:
            return f"{hours}:{minutes:02d}:{seconds:02d}"
        return f"{minutes}:{seconds:02d}"

    @staticmethod
    def _icon_path(name: str) -> Path:
        return assets_dir() / "icons" / "tabler" / name

    def _icon_pixmap(self, name: str, size: QSize) -> QPixmap:
        return QIcon(str(self._icon_path(name))).pixmap(size)

    def ensure_thumbnail_loaded(self) -> None:
        if self._thumbnail_load_started:
            return
        self._thumbnail_load_started = True
        self._load_thumbnail()

    def _load_thumbnail(self) -> None:
        if self._load_local_thumbnail():
            return
        self._thumbnail_url_queue = self._thumbnail_urls()
        self._load_next_thumbnail_url()

    def _thumbnail_key(self) -> tuple[str, str]:
        return ((self.candidate.thumbnail_url or "").strip(), self._local_thumbnail_path())

    def _local_thumbnail_path(self) -> str:
        metadata = self.candidate.raw_metadata if isinstance(self.candidate.raw_metadata, dict) else {}
        return str(metadata.get("thumbnail_path") or "").strip()

    def _load_local_thumbnail(self) -> bool:
        path_text = self._local_thumbnail_path()
        if not path_text:
            return False
        path = Path(path_text)
        if not path.is_file():
            return False
        pixmap = QPixmap(str(path))
        if pixmap.isNull():
            return False
        self._thumbnail_pixmap = pixmap
        if self._thumbnail_load_started:
            self._paint_thumbnail()
        return True

    def _load_next_thumbnail_url(self) -> None:
        if not self._thumbnail_url_queue:
            return
        request = QNetworkRequest(QUrl(self._thumbnail_url_queue.pop(0)))
        request.setRawHeader(
            b"User-Agent",
            b"Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            b"(KHTML, like Gecko) Chrome/120.0 Safari/537.36",
        )
        request.setRawHeader(b"Accept", b"image/jpeg,image/png,image/*;q=0.8,*/*;q=0.5")
        request.setRawHeader(b"Referer", b"https://app.envato.com/")
        reply = self._network.get(request)
        reply.finished.connect(lambda reply=reply: self._handle_thumbnail_reply(reply))

    def _handle_thumbnail_reply(self, reply) -> None:
        data = bytes(reply.readAll())
        reply.deleteLater()
        pixmap = QPixmap()
        if not data or not pixmap.loadFromData(data):
            if self._thumbnail_url_queue:
                self._load_next_thumbnail_url()
                return
            self.thumb.setText("Không tải được thumbnail")
            return
        self._thumbnail_pixmap = pixmap
        if self._thumbnail_load_started:
            self._paint_thumbnail()

    def _thumbnail_urls(self) -> list[str]:
        raw_url = html.unescape((self.candidate.thumbnail_url or "").strip())
        if not raw_url:
            return []

        urls = [raw_url]
        if "format=auto" in raw_url:
            urls.append(raw_url.replace("format=auto", "format=jpeg"))

        unique_urls: list[str] = []
        for url in urls:
            if url and url not in unique_urls:
                unique_urls.append(url)
        return unique_urls

    def _paint_thumbnail(self) -> None:
        if self._thumbnail_pixmap is None:
            return
        target_size = self.thumb.size()
        if target_size.width() <= 8 or target_size.height() <= 8:
            return
        scaled = self._thumbnail_pixmap.scaled(
            target_size,
            Qt.AspectRatioMode.KeepAspectRatioByExpanding,
            Qt.TransformationMode.SmoothTransformation,
        )
        cropped = QPixmap(target_size)
        cropped.fill(QColor("#0d1625"))
        painter = QPainter(cropped)
        x = int((target_size.width() - scaled.width()) / 2)
        y = int((target_size.height() - scaled.height()) / 2)
        painter.drawPixmap(x, y, scaled)
        painter.end()
        self.thumb.setText("")
        self.thumb.setPixmap(cropped)

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        if self._thumbnail_load_started:
            self._paint_thumbnail()

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self.set_selected_for_download(not self._selected_for_download, emit_signal=True)
            event.accept()
            return
        super().mousePressEvent(event)






