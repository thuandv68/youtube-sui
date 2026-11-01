"""Quản lý bảng Request Queue: dựng bảng, đổ row CSV, cập nhật trạng thái/màu, badge provider.

Tách khỏi `ui/main_window.py` để phần điều phối workflow không phải đụng tới chi tiết
QTableWidget. Controller tự giữ map row_id -> chỉ số dòng và "phase" hiện tại
(idle/search/download) vì nhãn trạng thái phụ thuộc phase.
"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QTableWidget,
    QTableWidgetItem,
    QWidget,
)

from features.footage.domain.models import (
    CANDIDATE_DOWNLOADED,
    CANDIDATE_DOWNLOADING,
    CANDIDATE_DOWNLOAD_ERROR,
    CANDIDATE_DOWNLOAD_PENDING,
    CANDIDATE_DOWNLOAD_STOPPED,
    CANDIDATE_REUSED,
    ROW_AI_ERROR,
    ROW_ASSET_DOWNLOADED,
    ROW_ASSET_PREFILLED,
    ROW_ASSET_REUSED,
    ROW_ERROR,
    ROW_FOUND,
    ROW_NO_RESULT,
    ROW_PENDING,
    ROW_SCORING,
    ROW_SEARCHING,
    ROW_SKIPPED,
    SearchInputRow,
)
from features.footage.domain.source_provider import DEFAULT_SOURCE_PROVIDER, infer_search_provider
from ui.widgets.follow_scroll import follow_table_row


PHASE_IDLE = "idle"
PHASE_SEARCH = "search"
PHASE_DOWNLOAD = "download"

PHOTO_BEAT_ICON = "🖼"

# Row đã có asset sẵn trong CSV - hiện nhãn ngay cả khi chưa bấm Start.
ASSET_READY_STATUSES = (ROW_ASSET_PREFILLED, ROW_ASSET_DOWNLOADED, ROW_ASSET_REUSED)

STATUS_COLUMN = 4

# (nhãn badge, nền, chữ, viền)
PROVIDER_BADGE_STYLES = {
    "envato": ("ENV", "#082f49", "#bae6fd", "#0284c7"),
    "pexels": ("PEX", "#052e1b", "#bbf7d0", "#16a34a"),
    "pixabay": ("PIX", "#3b2f0b", "#fde68a", "#d97706"),
    "wikimedia": ("WIKI", "#3b1d52", "#f3d5ff", "#a855f7"),
    "dvids": ("DVIDS", "#172554", "#dbeafe", "#3b82f6"),
}

ROW_STATUS_LABELS = {
    ROW_PENDING: "",
    ROW_SEARCHING: "Đang tìm...",
    ROW_SCORING: "Đang chấm điểm...",
    ROW_FOUND: "Đã chọn",
    ROW_NO_RESULT: "Không có kết quả",
    ROW_ERROR: "Lỗi tìm kiếm",
    ROW_AI_ERROR: "Lỗi AI",
    ROW_SKIPPED: "Bỏ qua",
    ROW_ASSET_PREFILLED: "Sẵn sàng",
    ROW_ASSET_DOWNLOADED: "Đã tải",
    ROW_ASSET_REUSED: "Dùng lại",
}

ROW_STATUS_COLORS = {
    ROW_PENDING: Qt.GlobalColor.gray,
    ROW_SEARCHING: Qt.GlobalColor.cyan,
    ROW_SCORING: Qt.GlobalColor.magenta,
    ROW_FOUND: Qt.GlobalColor.green,
    ROW_NO_RESULT: Qt.GlobalColor.yellow,
    ROW_ERROR: Qt.GlobalColor.red,
    ROW_AI_ERROR: Qt.GlobalColor.red,
    ROW_SKIPPED: Qt.GlobalColor.gray,
    ROW_ASSET_PREFILLED: Qt.GlobalColor.darkGreen,
    ROW_ASSET_DOWNLOADED: Qt.GlobalColor.green,
    ROW_ASSET_REUSED: Qt.GlobalColor.green,
}

DOWNLOAD_STATUS_LABELS = {
    CANDIDATE_DOWNLOAD_PENDING: "",
    CANDIDATE_DOWNLOADING: "Đang tải...",
    CANDIDATE_DOWNLOADED: "Đã tải",
    CANDIDATE_DOWNLOAD_ERROR: "Lỗi tải",
    CANDIDATE_DOWNLOAD_STOPPED: "Đã dừng",
    CANDIDATE_REUSED: "Dùng lại",
}

DOWNLOAD_STATUS_COLORS = {
    CANDIDATE_DOWNLOAD_PENDING: Qt.GlobalColor.gray,
    CANDIDATE_DOWNLOADING: Qt.GlobalColor.cyan,
    CANDIDATE_DOWNLOADED: Qt.GlobalColor.green,
    CANDIDATE_DOWNLOAD_ERROR: Qt.GlobalColor.red,
    CANDIDATE_DOWNLOAD_STOPPED: Qt.GlobalColor.yellow,
    CANDIDATE_REUSED: Qt.GlobalColor.green,
}


class QueueTableController:
    """Sở hữu QTableWidget của queue và mọi thao tác hiển thị trên đó."""

    def __init__(self) -> None:
        self.table = self._build_table()
        self.row_table_map: dict[str, int] = {}
        self.phase = PHASE_IDLE

    # --- Dựng bảng ---

    @staticmethod
    def _build_table() -> QTableWidget:
        table = QTableWidget(0, 5)
        table.setHorizontalHeaderLabels(["#", "ASSET", "NGUỒN", "TRUY VẤN HÌNH ẢNH", "TRẠNG THÁI"])
        table.verticalHeader().setVisible(False)
        table.setAlternatingRowColors(True)
        table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        table.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        header = table.horizontalHeader()
        header.setStretchLastSection(False)
        for column in (0, 1, 2, 4):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.Fixed)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        table.setColumnWidth(0, 44)
        table.setColumnWidth(1, 68)
        table.setColumnWidth(2, 54)
        table.setColumnWidth(4, 132)
        return table

    # --- Đổ dữ liệu / cập nhật ---

    def populate(self, rows: list[SearchInputRow]) -> None:
        """Đổ lại toàn bộ queue theo danh sách row CSV vừa import."""
        self.table.setRowCount(len(rows))
        self.row_table_map.clear()
        for index, row in enumerate(rows):
            self.row_table_map[row.row_id] = index
            values = [
                str(index + 1),
                self.beat_display_text(row),
                "",
                row.visual_query,
                self.row_status_text(row.status),
            ]
            for col, value in enumerate(values):
                item = QTableWidgetItem(value)
                item.setFlags(item.flags() ^ Qt.ItemFlag.ItemIsEditable)
                self.table.setItem(index, col, item)
            self.table.setCellWidget(index, 2, self.create_provider_badge(row))
            self.set_status(row.row_id, self.row_status_text(row.status), self.row_status_color(row.status))

    def set_status(self, row_id: str, text: str, color) -> None:
        table_row = self.row_table_map.get(row_id)
        if table_row is None:
            return
        item = self.table.item(table_row, STATUS_COLUMN)
        if not item:
            return
        item.setText(text)
        item.setForeground(color)

    def set_row_status(self, row: SearchInputRow) -> None:
        """Cập nhật ô status theo trạng thái search của row."""
        self.set_status(row.row_id, self.row_status_text(row.status), self.row_status_color(row.status))

    def scroll_to_row(self, row_id: str) -> None:
        table_row = self.row_table_map.get(row_id)
        if table_row is None:
            return
        follow_table_row(self.table, table_row)

    # --- Nhãn / màu ---

    def row_status_text(self, status: str) -> str:
        """Khi chưa chạy (idle) chỉ hiện nhãn của row đã có sẵn asset."""
        if self.phase == PHASE_IDLE and status not in ASSET_READY_STATUSES:
            return ""
        return ROW_STATUS_LABELS.get(status, status)

    @staticmethod
    def row_status_color(status: str):
        return ROW_STATUS_COLORS.get(status, Qt.GlobalColor.white)

    @staticmethod
    def download_status_text(status: str) -> str:
        return DOWNLOAD_STATUS_LABELS.get(status, status)

    @staticmethod
    def download_status_color(status: str):
        return DOWNLOAD_STATUS_COLORS.get(status, Qt.GlobalColor.white)

    # --- Hiển thị beat / provider ---

    @staticmethod
    def beat_display_text(row: SearchInputRow) -> str:
        beat = row.asset_id or row.beat_id or "NO_ASSET"
        if row.item_type == "photos":
            return f"{beat} {PHOTO_BEAT_ICON}"
        return beat

    @staticmethod
    def row_provider_key(row: SearchInputRow) -> str:
        return infer_search_provider(row.provider, row.visual_query) or DEFAULT_SOURCE_PROVIDER

    @staticmethod
    def create_provider_badge(row: SearchInputRow) -> QWidget:
        provider = QueueTableController.row_provider_key(row)
        label_text, bg, fg, border = PROVIDER_BADGE_STYLES.get(
            provider,
            ((provider[:3] or "SRC").upper(), "#1e293b", "#cbd5e1", "#475569"),
        )

        wrapper = QWidget()
        wrapper.setStyleSheet("background:transparent;")
        layout = QHBoxLayout(wrapper)
        layout.setContentsMargins(3, 0, 3, 0)
        layout.setSpacing(0)

        badge = QLabel(label_text)
        badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        badge.setFixedHeight(18)
        badge.setMinimumWidth(36)
        badge.setToolTip(f"Provider: {provider}")
        badge.setStyleSheet(
            f"background:{bg}; color:{fg}; border:1px solid {border}; "
            "border-radius:5px; padding:0 5px; font-size:10px; font-weight:800;"
        )
        layout.addWidget(badge, 0, Qt.AlignmentFlag.AlignCenter)
        return wrapper
