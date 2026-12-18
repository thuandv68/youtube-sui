"""Trang "Tạo video Muse/Meta": danh sách bên trái, card kết quả bên phải; không có cấu hình model/thời lượng.

Chọn bên tạo video: Muse, Meta AI hoặc cả hai song song (ChatVideoDispatcher). Hai bên dùng chung CSV,
bảng và card; mỗi bên có trạng thái kết nối + tài khoản riêng.
"""

from __future__ import annotations

import time
from pathlib import Path

from PySide6.QtCore import QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QSplitter,
    QTableWidget,
    QVBoxLayout,
    QWidget,
)

from features.generation.application.chat_video_dispatcher import (
    MODE_BOTH,
    MODE_LABELS,
    MODE_META,
    MODE_MUSE,
    MODE_MUSE2,
    MODE_MUSE3,
    UI_MODES,
    ChatVideoDispatcher,
)
from features.generation.domain.models import JOB_DONE, JOB_DOWNLOADING, JOB_ERROR, JOB_GENERATING, JOB_PENDING, VideoJob
from features.generation.domain.muse import MUSE_BATCH_MAX, MUSE_BATCH_MIN, MUSE_BATCH_RECOMMENDED_MAX
from features.generation.project.csv_loader import VideoCsvError, load_veo3_jobs, output_dir_for_csv
from features.generation.project.job_store import load_chat_video_mode, load_muse_batch_size, save_chat_video_mode, save_muse_batch_size
from features.generation.ui.video_card import FrameGrabber, VideoCard
from features.generation.ui.video_page import BAR_COLOR, BUTTON_STYLE, FIELD_STYLE, LABEL_STYLE, PANEL_BG, STATUS_TEXT, AlertBanner, _icon
from providers.muse.muse_client import MUSE_ERROR, MUSE_LOADING, MUSE_NOT_LOGGED_IN, MUSE_READY
from ui.widgets.csv_dialog import choose_csv_file
from ui.widgets.follow_scroll import follow_scroll_widget, follow_table_row


class MuseVideoPage(QWidget):
    """Trang tạo video Muse/Meta AI. Chỉ render state và gửi lệnh cho ChatVideoDispatcher."""

    log_message = Signal(str, str)
    logs_toggle_requested = Signal()
    # Người dùng cần đăng nhập Muse / Meta AI trong browser của app.
    open_login_requested = Signal()
    open_meta_login_requested = Signal()

    def __init__(self, runner: ChatVideoDispatcher, client, meta_client, parent: QWidget | None = None, *, client2=None, client3=None) -> None:
        super().__init__(parent)
        self.runner = runner
        self.client = client
        self.meta_client = meta_client
        # Trang điều khiển luồng Muse 2/3 (chế độ Muse ×2/×3); None = không có.
        self.client2 = client2
        self.client3 = client3
        self.jobs: list[VideoJob] = []
        self.csv_path: Path | None = None
        self.cards: dict[str, VideoCard] = {}
        self._row_widgets: dict[str, tuple[QProgressBar, QLabel, QPushButton]] = {}
        # Dòng gần nhất đã cuộn theo, để mỗi job chỉ kích hoạt cuộn một lần khi bắt đầu tạo.
        self._followed_key: str | None = None
        self.grabber = FrameGrabber(self)
        self._build()
        self._set_client_status(client.state, client.message)
        self._set_meta_status(meta_client.state, meta_client.message)
        if client2 is not None:
            self._set_client2_status(client2.state, client2.message)
            client2.state_changed.connect(self._set_client2_status)
        if client3 is not None:
            self._set_client3_status(client3.state, client3.message)
            client3.state_changed.connect(self._set_client3_status)

        runner.job_changed.connect(self._on_job_changed)
        runner.log_message.connect(self.log_message)
        runner.running_changed.connect(self._on_running_changed)
        runner.alert.connect(lambda level, text: self.alert.show_message("alert", level, text))
        client.state_changed.connect(self._set_client_status)
        meta_client.state_changed.connect(self._set_meta_status)

        # Luồng Muse đang chờ tài khoản hết tạm nghỉ: tên luồng → (lúc chạy tiếp, tài khoản sẽ dùng).
        self._account_waits: dict[str, tuple[float, str]] = {}

        self._tick = QTimer(self)
        self._tick.setInterval(1000)
        self._tick.timeout.connect(self._refresh_active)
        self._tick.start()
        self._sync_controls()

    def set_account_text(self, text: str) -> None:
        """Tài khoản Muse đang dùng (hiện cạnh trạng thái kết nối)."""
        self.account_label.setText(f"· {text}" if text else "")

    def set_account2_text(self, text: str) -> None:
        self.account2_label.setText(f"· {text}" if text else "")

    def set_account3_text(self, text: str) -> None:
        self.account3_label.setText(f"· {text}" if text else "")

    def set_meta_account_text(self, text: str) -> None:
        self.meta_account_label.setText(f"· {text}" if text else "")

    # ================= dựng giao diện =================

    def _build(self) -> None:
        layout = QHBoxLayout(self)
        layout.setContentsMargins(8, 6, 8, 6)
        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.setHandleWidth(1)
        splitter.setStyleSheet("QSplitter::handle { background:#1b283b; }")
        splitter.addWidget(self._build_left())
        splitter.addWidget(self._build_right())
        splitter.setSizes([440, 900])
        layout.addWidget(splitter, 1)

    def _build_left(self) -> QWidget:
        panel = QFrame()
        panel.setObjectName("MuseLeft")
        panel.setStyleSheet(f"QFrame#MuseLeft {{ background:{PANEL_BG}; border:0; }}")
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(12)

        file_row = QHBoxLayout()
        self.csv_edit = QLineEdit()
        self.csv_edit.setReadOnly(True)
        self.csv_edit.setPlaceholderText("Chọn file CSV project")
        self.csv_edit.setMinimumHeight(34)
        self.csv_edit.setStyleSheet("background:#0b1220; border:1px solid #233047; border-radius:8px; color:#aab5c5; padding:7px 10px;")
        file_row.addWidget(self.csv_edit, 1)
        self.csv_btn = QPushButton("Chọn CSV")
        self.csv_btn.setIcon(_icon("folder-open.svg"))
        self.csv_btn.setIconSize(QSize(16, 16))
        self.csv_btn.setMinimumHeight(34)
        self.csv_btn.setStyleSheet(BUTTON_STYLE)
        self.csv_btn.clicked.connect(self._choose_csv)
        file_row.addWidget(self.csv_btn)
        layout.addLayout(file_row)

        head = QHBoxLayout()
        title = QLabel("Danh sách video")
        title.setStyleSheet("background:transparent; color:#f7f9ff; font-size:15px; font-weight:700;")
        head.addWidget(title)
        head.addStretch(1)
        self.summary_label = QLabel("")
        self.summary_label.setStyleSheet("background:transparent; color:#6f7c91;")
        head.addWidget(self.summary_label)
        layout.addLayout(head)

        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["#", "ASSET", "TIẾN TRÌNH", "TRẠNG THÁI"])
        self.table.verticalHeader().setVisible(False)
        self.table.setShowGrid(False)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.table.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.Fixed)
        header.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self.table.setColumnWidth(0, 44)
        self.table.setColumnWidth(1, 108)
        self.table.setColumnWidth(3, 116)
        self.table.verticalHeader().setDefaultSectionSize(34)
        self.table.setStyleSheet(
            "QTableWidget { background:#0f1726; border:1px solid #27364d; border-radius:10px; color:#d6deee; }"
            "QTableWidget::item { border-bottom:1px solid #172338; padding-left:6px; }"
            "QHeaderView::section { background:#111a2a; color:#6f7c91; border:0; border-bottom:1px solid #27364d;"
            " padding:7px 6px; font-size:11px; font-weight:700; }"
            # Bảng có stylesheet thì thanh cuộn rơi về nền sọc caro mặc định của Windows: tô lại rãnh và tay kéo.
            "QScrollBar:vertical { background:#0f1726; width:10px; margin:0; border:0; }"
            "QScrollBar::handle:vertical { background:#34445e; min-height:28px; border-radius:4px; margin:1px; }"
            "QScrollBar::handle:vertical:hover { background:#46597a; }"
            "QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height:0; border:0; background:none; }"
            "QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background:none; }"
        )
        layout.addWidget(self.table, 1)

        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setTextVisible(False)
        self.progress_bar.setFixedHeight(4)
        self.progress_bar.setStyleSheet(
            "QProgressBar { background:#1f2b40; border:0; border-radius:2px; }"
            " QProgressBar::chunk { background:#4ade80; border-radius:2px; }"
        )
        self.progress_bar.hide()
        layout.addWidget(self.progress_bar)
        self.progress_label = QLabel("")
        self.progress_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.progress_label.setWordWrap(True)
        self.progress_label.setStyleSheet("background:transparent; color:#aab5c5; font-size:12px;")
        layout.addWidget(self.progress_label)

        self.alert = AlertBanner()
        layout.addWidget(self.alert)

        self.status_dot, self.status_label, self.account_label, self.muse_status_row = self._status_row(layout)
        self.status2_dot, self.status2_label, self.account2_label, self.muse2_status_row = self._status_row(layout)
        self.status3_dot, self.status3_label, self.account3_label, self.muse3_status_row = self._status_row(layout)
        self.meta_status_dot, self.meta_status_label, self.meta_account_label, self.meta_status_row = self._status_row(layout)

        # Bên tạo video: song song thì mỗi bên tự lấy batch kế, một bên hết hạn mức thì bên kia làm nốt.
        mode_row = QHBoxLayout()
        mode_row.setSpacing(8)
        mode_label = QLabel("Tạo bằng")
        mode_label.setStyleSheet(LABEL_STYLE + " font-size:12px;")
        mode_row.addWidget(mode_label)
        mode_row.addStretch(1)
        self.mode_combo = QComboBox()
        for mode in UI_MODES:
            if (mode == MODE_MUSE2 and self.client2 is None) or (mode == MODE_MUSE3 and (self.client2 is None or self.client3 is None)):
                continue
            self.mode_combo.addItem(MODE_LABELS[mode], mode)
        self.mode_combo.setToolTip(
            "Muse ×1: một tài khoản Muse tạo lần lượt từng batch.\n"
            "Muse ×2 / ×3: hai / ba tài khoản Muse cùng tạo (mỗi luồng một trang riêng), luồng nào rảnh thì lấy batch kế; "
            "một luồng hết hạn mức thì đổi sang tài khoản khác chưa dùng, hết tài khoản thì các luồng còn lại làm nốt.\n"
            "Muse ×3 cần ít nhất 3 tài khoản Muse."
        )
        self.mode_combo.setStyleSheet("QComboBox { " + FIELD_STYLE + " }")
        self.mode_combo.setMinimumWidth(200)
        # Mở app luôn ở Muse ×3 (người dùng chọn Muse ×1/×2 khi cần, chỉ trong phiên đó).
        mode = next((m for m in (MODE_MUSE3, MODE_MUSE2) if self.mode_combo.findData(m) >= 0), MODE_MUSE)
        self.mode_combo.setCurrentIndex(max(0, self.mode_combo.findData(mode)))
        self.runner.set_mode(mode)
        self.mode_combo.currentIndexChanged.connect(self._on_mode_changed)
        mode_row.addWidget(self.mode_combo)
        layout.addLayout(mode_row)
        self._sync_status_rows()

        # Số prompt gửi trong một tin Muse; 1 = mỗi tin 1 video như trước.
        batch_row = QHBoxLayout()
        batch_row.setSpacing(8)
        batch_label = QLabel("Số prompt mỗi tin")
        batch_label.setStyleSheet(LABEL_STYLE + " font-size:12px;")
        batch_label.setToolTip("Gửi nhiều prompt trong một tin, trang trả cả batch một lần. Chạy song song thì mỗi bên gửi chừng này prompt/tin.")
        batch_row.addWidget(batch_label)
        batch_row.addStretch(1)
        self.batch_spin = QSpinBox()
        self.batch_spin.setRange(MUSE_BATCH_MIN, MUSE_BATCH_MAX)
        self.runner.set_batch_size(load_muse_batch_size())
        self.batch_spin.setValue(self.runner.batch_size)
        self.batch_spin.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.batch_spin.setFixedWidth(64)
        self.batch_spin.setStyleSheet("QSpinBox { " + FIELD_STYLE + " }")
        self.batch_spin.valueChanged.connect(self._on_batch_size_changed)
        batch_row.addWidget(self.batch_spin)
        layout.addLayout(batch_row)
        self.batch_hint = QLabel(
            f"Muse/Meta khuyên tối đa {MUSE_BATCH_RECOMMENDED_MAX} prompt/tin: batch lớn chờ lâu hơn, "
            "gặp sự cố thì lỗi cả batch."
        )
        self.batch_hint.setWordWrap(True)
        self.batch_hint.setStyleSheet("background:transparent; color:#facc15; font-size:11px;")
        layout.addWidget(self.batch_hint)
        self._sync_batch_hint()

        actions = QHBoxLayout()
        actions.setSpacing(10)
        self.start_btn = QPushButton("Bắt đầu tạo")
        self.start_btn.setIcon(_icon("player-play.svg"))
        self.start_btn.setIconSize(QSize(16, 16))
        self.start_btn.setMinimumHeight(42)
        self.start_btn.setStyleSheet(
            "QPushButton { background:#16a34a; border:1px solid #16a34a; border-radius:9px; color:#ffffff; font-weight:700; font-size:14px; }"
            "QPushButton:hover { background:#22c55e; }"
            "QPushButton:disabled { background:#11331f; border:1px solid #1f6b3a; color:#7fb995; }"
        )
        self.start_btn.clicked.connect(self._start_all)
        actions.addWidget(self.start_btn, 1)
        self.stop_btn = QPushButton("Dừng")
        self.stop_btn.setIcon(_icon("square.svg"))
        self.stop_btn.setIconSize(QSize(14, 14))
        self.stop_btn.setMinimumHeight(42)
        self.stop_btn.setStyleSheet(
            "QPushButton { background:#1d2a3d; border:1px solid #34445e; border-radius:9px; color:#fca5a5; font-weight:700; font-size:14px; }"
            "QPushButton:hover { background:#3a1620; border:1px solid #7f1d1d; }"
            "QPushButton:disabled { color:#6f7c91; }"
        )
        self.stop_btn.clicked.connect(self._stop)
        actions.addWidget(self.stop_btn, 1)
        layout.addLayout(actions)
        return panel

    def _build_right(self) -> QWidget:
        panel = QFrame()
        panel.setObjectName("MuseRight")
        panel.setStyleSheet(f"QFrame#MuseRight {{ background:{PANEL_BG}; border:0; }}")
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(12, 10, 8, 8)
        layout.setSpacing(10)

        head = QHBoxLayout()
        head.setSpacing(8)
        title = QLabel("Kết quả")
        title.setStyleSheet("background:transparent; color:#f7f9ff; font-size:15px; font-weight:700;")
        head.addWidget(title)
        self.selection_label = QLabel("")
        self.selection_label.setStyleSheet("background:transparent; color:#6f7c91;")
        head.addWidget(self.selection_label)
        head.addStretch(1)
        self.regen_btn = QPushButton("Tạo lại đã chọn")
        self.regen_btn.setIcon(_icon("refresh.svg"))
        self.regen_btn.setStyleSheet(BUTTON_STYLE)
        self.regen_btn.clicked.connect(self._regenerate_selected)
        self.regen_btn.hide()
        head.addWidget(self.regen_btn)
        self.select_all_btn = QPushButton("Chọn tất cả")
        self.select_all_btn.setStyleSheet(BUTTON_STYLE)
        self.select_all_btn.clicked.connect(self._toggle_select_all)
        head.addWidget(self.select_all_btn)
        self.open_dir_btn = QPushButton("Mở thư mục")
        self.open_dir_btn.setIcon(_icon("folder-open.svg"))
        self.open_dir_btn.setStyleSheet(BUTTON_STYLE)
        self.open_dir_btn.clicked.connect(self._open_output_dir)
        head.addWidget(self.open_dir_btn)
        logs_btn = QPushButton("Nhật ký")
        logs_btn.setIcon(_icon("notes.svg"))
        logs_btn.setStyleSheet(BUTTON_STYLE)
        logs_btn.clicked.connect(self.logs_toggle_requested)
        head.addWidget(logs_btn)
        layout.addLayout(head)

        self.grid_host = QWidget()
        self.grid_host.setStyleSheet(f"background:{PANEL_BG};")
        self.grid = QGridLayout(self.grid_host)
        self.grid.setContentsMargins(4, 4, 4, 4)
        self.grid.setHorizontalSpacing(14)
        self.grid.setVerticalSpacing(14)
        self.grid.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        self.empty_label = QLabel("Chọn CSV có các dòng item_type=veo3 rồi bấm Bắt đầu tạo.")
        self.empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_label.setStyleSheet("background:transparent; color:#6f7c91; padding:60px;")

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setStyleSheet(f"QScrollArea {{ border:0; background:{PANEL_BG}; }}")
        self.scroll.setWidget(self.grid_host)
        layout.addWidget(self.scroll, 1)
        self._relayout_cards()
        return panel

    # ================= CSV =================

    def _choose_csv(self) -> None:
        path = choose_csv_file(self)
        if path:
            self.load_csv(path)

    def load_csv(self, path: str) -> None:
        if self.runner.running:
            return
        try:
            jobs = load_veo3_jobs(path)
        except VideoCsvError as exc:
            QMessageBox.warning(self, "CSV không dùng được", str(exc))
            return
        self.csv_path = Path(path).resolve()
        self.csv_edit.setText(str(self.csv_path))
        self.jobs = jobs
        self._followed_key = None
        self.runner.set_project(self.csv_path)
        done = sum(1 for job in jobs if job.status == JOB_DONE)
        self.runner.record("INFO", f"CSV tạo video: {len(jobs)} dòng veo3, {done} đã xong, {len(self._pending_jobs())} chưa tạo.")
        self._populate_table()
        self._rebuild_cards()
        self.alert.dismiss()
        self._sync_controls()

    # ================= bảng =================

    @staticmethod
    def _row_key(job: VideoJob) -> str:
        return job.asset_id + f"#{job.row_number}"

    def _populate_table(self) -> None:
        self.table.setRowCount(len(self.jobs))
        self._row_widgets.clear()
        for row, job in enumerate(self.jobs):
            index_label = QLabel(str(job.index))
            index_label.setStyleSheet("background:transparent; color:#6f7c91; padding-left:8px;")
            self.table.setCellWidget(row, 0, index_label)
            asset = QLabel(job.asset_id)
            asset.setStyleSheet("background:transparent; color:#f7f9ff; font-family:Consolas; font-size:12px; padding-left:6px;")
            asset.setToolTip(job.prompt)
            self.table.setCellWidget(row, 1, asset)

            bar = QProgressBar()
            bar.setRange(0, 100)
            bar.setTextVisible(False)
            bar.setFixedHeight(4)
            bar_wrap = QWidget()
            bar_layout = QHBoxLayout(bar_wrap)
            bar_layout.setContentsMargins(6, 0, 8, 0)
            bar_layout.addWidget(bar)
            self.table.setCellWidget(row, 2, bar_wrap)

            status_wrap = QWidget()
            status_layout = QHBoxLayout(status_wrap)
            status_layout.setContentsMargins(6, 0, 6, 0)
            status_layout.setSpacing(4)
            status = QLabel("")
            status_layout.addWidget(status)
            status_layout.addStretch(1)
            retry = QPushButton("↻")
            retry.setFixedSize(22, 22)
            retry.setCursor(Qt.CursorShape.PointingHandCursor)
            retry.setToolTip("Tạo lại")
            retry.setStyleSheet(
                "QPushButton { background:transparent; border:1px solid #34445e; border-radius:6px; color:#aab5c5; padding:0; }"
                "QPushButton:hover { background:#1d2a3d; color:#ffffff; }"
            )
            retry.clicked.connect(lambda checked=False, job=job: self._retry_job(job))
            status_layout.addWidget(retry)
            self.table.setCellWidget(row, 3, status_wrap)
            self._row_widgets[self._row_key(job)] = (bar, status, retry)
            self._refresh_row(job)
        self._update_summary()

    def _refresh_row(self, job: VideoJob, now: float | None = None) -> None:
        widgets = self._row_widgets.get(self._row_key(job))
        if widgets is None:
            return
        bar, status, retry = widgets
        now = now or time.time()
        progress = job.progress(now) if job.status != JOB_ERROR else 100
        bar.setValue(progress)
        color = BAR_COLOR.get(job.status, "#1f2b40")
        bar.setStyleSheet(
            f"QProgressBar {{ background:#1f2b40; border:0; border-radius:2px; }} QProgressBar::chunk {{ background:{color}; border-radius:2px; }}"
        )
        text, fg = STATUS_TEXT.get(job.status, ("", "#6f7c91"))
        if job.status == JOB_GENERATING:
            text = f"{progress}%"
        elif job.status == JOB_PENDING and self.runner.is_queued(job):
            text = "Trong hàng đợi"
        status.setText(text)
        status.setStyleSheet(f"background:transparent; color:{fg}; font-size:12px;")
        status.setToolTip(job.error if job.status == JOB_ERROR else "")
        retry.setVisible(job.status == JOB_ERROR)

    def _update_summary(self) -> None:
        done = sum(1 for job in self.jobs if job.status == JOB_DONE)
        errors = sum(1 for job in self.jobs if job.status == JOB_ERROR)
        text = f"{done} / {len(self.jobs)} xong" if self.jobs else ""
        if errors:
            text += f" · {errors} lỗi"
        self.summary_label.setText(text)
        self._update_progress()

    def _update_progress(self, now: float | None = None) -> None:
        total = len(self.jobs)
        done = sum(1 for job in self.jobs if job.status == JOB_DONE)
        self.progress_bar.setValue(int(done * 100 / total) if total else 0)
        self.progress_bar.setVisible(bool(total))
        if not self.runner.running:
            self.progress_label.setText("")
            return
        now = now or time.time()
        parts = [f"{done}/{total} xong"]
        for job in self.jobs:
            if job.status in {JOB_GENERATING, JOB_DOWNLOADING}:
                state = "tải về" if job.status == JOB_DOWNLOADING else f"{job.progress(now)}%"
                provider = self.runner.provider_of(job)
                parts.append(f"{provider + ' ' if provider else ''}đang tạo {job.asset_id} ({state})")
        queued = self.runner.queued_count()
        if queued:
            parts.append(f"{queued} chờ gửi")
        if self.runner.stopping:
            parts.append("đang dừng")
        self.progress_label.setText(" · ".join(parts))

    # ================= card =================

    def _rebuild_cards(self) -> None:
        """Card chỉ hiển thị video tạo trong phiên này; video xong từ trước chỉ đánh dấu trong bảng."""
        for card in self.cards.values():
            card.setParent(None)
            card.deleteLater()
        self.cards.clear()
        self.grid_host.setMinimumHeight(0)
        self._relayout_cards()
        self._update_selection()

    def _ensure_card(self, job: VideoJob) -> VideoCard:
        key = self._row_key(job)
        card = self.cards.get(key)
        if card is None:
            card = VideoCard(job, self.grabber)
            card.retry_requested.connect(self._retry_job)
            card.selection_changed.connect(lambda *_: self._update_selection())
            card.open_requested.connect(self._open_video)
            self.cards[key] = card
        return card

    def _relayout_cards(self) -> None:
        while self.grid.count():
            item = self.grid.takeAt(0)
            widget = item.widget()
            if widget is not None and widget is not self.empty_label:
                widget.setParent(self.grid_host)
        visible = [self.cards[self._row_key(job)] for job in self.jobs if self._row_key(job) in self.cards]
        if not visible:
            self.grid.addWidget(self.empty_label, 0, 0)
            self.empty_label.show()
            return
        self.empty_label.hide()
        scrollbar = self.scroll.verticalScrollBar().sizeHint().width()
        available = max(260, self.scroll.width() - scrollbar - 16)
        columns = max(1, min(4, (available + 14) // (260 + 14)))
        width = int((available - (columns - 1) * 14) / columns)
        for position, card in enumerate(visible):
            card.set_width(width)
            self.grid.addWidget(card, position // columns, position % columns)
            card.show()
        # Chiều cao tối thiểu do cuộn theo dõi nới ra (follow_scroll_widget) lấn quyền chiều cao layout tự tính:
        # thêm card mà không nâng theo thì các hàng bị dồn lại, card đè lên nhau.
        needed = self.grid_host.minimumSizeHint().height()
        if self.grid_host.minimumHeight() < needed:
            self.grid_host.setMinimumHeight(needed)

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        QTimer.singleShot(0, self._relayout_cards)

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        # Card tạo lúc trang đang ẩn (vd. đang ở tab Đăng nhập Muse / Tìm footage) được xếp với kích thước cũ:
        # mở trang thì xếp lại theo kích thước hiện tại và kéo khung nhìn về chỗ có card.
        QTimer.singleShot(0, self._on_page_shown)

    def _on_page_shown(self) -> None:
        if not self.isVisible():
            return
        self._relayout_cards()
        if not self.cards:
            return
        bar = self.scroll.verticalScrollBar()
        before = bar.value()
        view_top, view_bottom = before, before + self.scroll.viewport().height()
        shown = [card for card in self.cards.values() if card.isVisible()]
        bottom = max((card.geometry().bottom() for card in shown), default=0)
        in_view = sum(1 for card in shown if card.geometry().bottom() >= view_top and card.geometry().top() <= view_bottom)
        if shown and not in_view:
            # Khung nhìn kẹt ở khoảng trống bên dưới card (chiều cao nới cho cuộn theo dõi): đưa hàng cuối vào khung.
            bar.setValue(max(0, bottom - self.scroll.viewport().height() + 8))
        diag = getattr(self.runner, "diag", None)
        if diag is not None:
            diag(
                f"mở trang Muse: card={len(self.cards)} hiện={len(shown)} trong_khung={in_view} "
                f"host={self.grid_host.geometry().getRect()} viewport={self.scroll.viewport().size().toTuple()} "
                f"cuộn={before}->{bar.value()}/{bar.maximum()} empty_label={self.empty_label.isVisible()}"
            )

    def _update_selection(self) -> None:
        selected = [card for card in self.cards.values() if card.is_selected()]
        selectable = [card for card in self.cards.values() if card.is_selectable()]
        self.selection_label.setText(f"{len(selected)} đã chọn" if selected else "")
        self.regen_btn.setVisible(bool(selected))
        self.regen_btn.setText(f"Tạo lại {len(selected)} video")
        self.select_all_btn.setText("Bỏ chọn" if selectable and len(selected) == len(selectable) else "Chọn tất cả")
        self.select_all_btn.setEnabled(bool(selectable))

    def _toggle_select_all(self) -> None:
        selectable = [card for card in self.cards.values() if card.is_selectable()]
        target = not (selectable and all(card.is_selected() for card in selectable))
        for card in selectable:
            card.set_selected(target)
        self._update_selection()

    # ================= trạng thái từ runner =================

    def _on_job_changed(self, job: VideoJob) -> None:
        self._refresh_row(job)
        key = self._row_key(job)
        if job.status != JOB_PENDING or key in self.cards:
            new_card = key not in self.cards
            card = self._ensure_card(job)
            card.refresh()
            if new_card:
                self._relayout_cards()
                QTimer.singleShot(0, lambda card=card: follow_scroll_widget(self.scroll, card, self.grid.verticalSpacing(), extend=True))
        if job.status == JOB_GENERATING and key != self._followed_key:
            self._followed_key = key
            self._follow_row(job)
        self._update_summary()
        self._update_selection()
        self._sync_controls()

    def _follow_row(self, job: VideoJob) -> None:
        for row, item in enumerate(self.jobs):
            if item is job:
                follow_table_row(self.table, row)
                return

    def _refresh_active(self) -> None:
        if not self.runner.running:
            return
        now = time.time()
        self._update_progress(now)
        for job in self.jobs:
            if job.status in {JOB_GENERATING, JOB_DOWNLOADING}:
                self._refresh_row(job, now)
                card = self.cards.get(self._row_key(job))
                if card is not None:
                    card.refresh(now)

    def _on_running_changed(self, running: bool) -> None:
        self._sync_controls()
        self._update_progress()
        for job in self.jobs:
            self._refresh_row(job)
        if not running:
            done = sum(1 for job in self.jobs if job.status == JOB_DONE)
            self.runner.record("INFO", f"Tạo video: {done}/{len(self.jobs)} video đã có.")

    @staticmethod
    def _status_row(layout: QVBoxLayout) -> tuple[QLabel, QLabel, QLabel, QWidget]:
        row = QWidget()
        row.setStyleSheet("background:transparent;")
        row_layout = QHBoxLayout(row)
        row_layout.setContentsMargins(0, 0, 0, 0)
        row_layout.setSpacing(6)
        row_layout.addStretch(1)
        dot = QLabel("●")
        row_layout.addWidget(dot)
        label = QLabel("")
        label.setStyleSheet("background:transparent; color:#6f7c91; font-size:11px;")
        row_layout.addWidget(label)
        account = QLabel("")
        account.setStyleSheet("background:transparent; color:#6f7c91; font-size:11px;")
        row_layout.addWidget(account)
        row_layout.addStretch(1)
        layout.addWidget(row)
        return dot, label, account, row

    @staticmethod
    def _state_color(state: str) -> str:
        return {
            MUSE_READY: "#4ade80",
            MUSE_LOADING: "#facc15",
            MUSE_ERROR: "#f87171",
            MUSE_NOT_LOGGED_IN: "#f87171",
        }.get(state, "#6f7c91")

    def set_account_wait(self, lane: str, until: float, account: str) -> None:
        """Bộ quản lý tài khoản của một luồng báo đang chờ (until > 0) hoặc hết chờ: hiện/ẩn thông báo trên trang."""
        if until > 0:
            self._account_waits[lane] = (until, account)
        else:
            self._account_waits.pop(lane, None)
        if not self._account_waits:
            self.alert.hide_kind("account_wait")
            return
        soonest, name = min(self._account_waits.values())
        when = time.strftime("%H:%M %d/%m" if soonest - time.time() > 20 * 3600 else "%H:%M", time.localtime(soonest))
        left = self.runner.queued_count() + self.runner.active_count()
        lanes = f" ({len(self._account_waits)} luồng đang chờ)" if len(self._account_waits) > 1 else ""
        # Chỉ một phần luồng chờ (luồng khác vẫn đang tạo bằng tài khoản còn lại): ghi rõ luồng nào, không báo
        # "HẾT TÀI KHOẢN" chung (18/12/2026: Muse 1, 2 vẫn chạy, Muse 3 chờ mà thông báo như hết sạch tài khoản).
        lane_runners = getattr(self.runner, "runners", lambda: [])()
        total = len(lane_runners)
        waiting = sorted(self._account_waits)
        if total and len(waiting) < total:
            title = f"●  {', '.join(waiting).upper()} CHỜ TÀI KHOẢN TỚI {when} · LUỒNG KHÁC VẪN CHẠY"
            what = (
                f"{', '.join(waiting)} không còn tài khoản rảnh (tài khoản còn lại đang được luồng khác dùng hoặc "
                f"đang tạm nghỉ). Tới {when} sẽ chạy tiếp"
            )
        else:
            title = f"●  HẾT TÀI KHOẢN · CHỜ TỚI {when}"
            what = f"Mọi tài khoản Muse đang hết lượt video{lanes}. Tới {when} sẽ tạo tiếp"
        self.alert.show_message(
            "account_wait", "WARN",
            title,
            [("＋ Thêm tài khoản", self.open_login_requested.emit)],
            inline=True,
            tooltip=(
                f"{what}"
                f"{f' {left} video' if left else ''} bằng \"{name}\".\n"
                "Thêm tài khoản mới (Thêm nhanh) để chạy tiếp ngay, không phải chờ."
            ),
        )

    def _set_client_status(self, state: str, message: str) -> None:
        self.status_dot.setStyleSheet(f"background:transparent; color:{self._state_color(state)}; font-size:10px;")
        self.status_label.setText(message or "Muse chưa kết nối")
        if state == MUSE_NOT_LOGGED_IN:
            self.alert.show_message(
                "login", "ERROR", "Chưa đăng nhập Muse trong app. Đăng nhập rồi bấm Bắt đầu tạo lại.",
                [("Đăng nhập Muse", self.open_login_requested.emit)],
            )
        elif state == MUSE_READY:
            self.alert.hide_kind("login")

    def _set_client2_status(self, state: str, message: str) -> None:
        self.status2_dot.setStyleSheet(f"background:transparent; color:{self._state_color(state)}; font-size:10px;")
        self.status2_label.setText(message or "Muse 2 chưa kết nối")

    def _set_client3_status(self, state: str, message: str) -> None:
        self.status3_dot.setStyleSheet(f"background:transparent; color:{self._state_color(state)}; font-size:10px;")
        self.status3_label.setText(message or "Muse 3 chưa kết nối")

    def _set_meta_status(self, state: str, message: str) -> None:
        self.meta_status_dot.setStyleSheet(f"background:transparent; color:{self._state_color(state)}; font-size:10px;")
        self.meta_status_label.setText(message or "Meta AI chưa kết nối")
        if state == MUSE_NOT_LOGGED_IN:
            self.alert.show_message(
                "meta_login", "ERROR", "Chưa đăng nhập Meta AI trong app. Thêm tài khoản/đăng nhập rồi bấm Bắt đầu tạo lại.",
                [("Đăng nhập Meta AI", self.open_meta_login_requested.emit)],
            )
        elif state == MUSE_READY:
            self.alert.hide_kind("meta_login")

    def _sync_status_rows(self) -> None:
        mode = self.runner.mode
        self.muse_status_row.setVisible(mode in (MODE_BOTH, MODE_MUSE, MODE_MUSE2, MODE_MUSE3))
        self.muse2_status_row.setVisible(mode in (MODE_MUSE2, MODE_MUSE3))
        self.muse3_status_row.setVisible(mode == MODE_MUSE3)
        self.meta_status_row.setVisible(mode in (MODE_BOTH, MODE_META) and mode in UI_MODES)

    def _on_mode_changed(self) -> None:
        mode = self.mode_combo.currentData()
        self.runner.set_mode(mode)
        save_chat_video_mode(mode)
        self._sync_status_rows()

    # ================= lệnh =================

    def _pending_jobs(self) -> list[VideoJob]:
        return [job for job in self.jobs if job.status == JOB_PENDING]

    def _start_all(self) -> None:
        jobs = self._pending_jobs()
        if not jobs:
            return
        answer = QMessageBox.question(
            self, "Bắt đầu tạo video",
            self._start_question(len(jobs)),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.Yes,
        )
        if answer == QMessageBox.StandardButton.Yes:
            self.runner.enqueue(jobs)

    def _on_batch_size_changed(self, size: int) -> None:
        self.runner.set_batch_size(size)
        save_muse_batch_size(self.runner.batch_size)
        self._sync_batch_hint()

    def _sync_batch_hint(self) -> None:
        self.batch_hint.setVisible(self.runner.batch_size > MUSE_BATCH_RECOMMENDED_MAX)

    def _provider_text(self) -> str:
        return {
            MODE_MUSE: "Muse", MODE_META: "Meta AI", MODE_MUSE2: "2 tài khoản Muse (song song)",
            MODE_MUSE3: "3 tài khoản Muse (song song)",
        }.get(self.runner.mode, "Muse và Meta AI (song song)")

    def _start_question(self, count: int) -> str:
        size = self.runner.batch_size
        where = self._provider_text()
        if size <= 1:
            return f"Gửi lần lượt {count} prompt lên {where} (mỗi tin 1 video 16:9). Tiếp tục?"
        return f"Gửi {count} prompt lên {where}, mỗi tin tối đa {size} prompt (mỗi prompt 1 video 16:9). Tiếp tục?"

    def _retry_job(self, job: VideoJob) -> None:
        if job.is_active or self.runner.is_queued(job):
            return
        self.runner.enqueue([job], allow_resubmit=True)

    def _regenerate_selected(self) -> None:
        cards = [card for card in self.cards.values() if card.is_selected()]
        if not cards:
            return
        answer = QMessageBox.question(
            self, "Tạo lại video đã chọn", f"Gửi lại {len(cards)} prompt lên {self._provider_text()}? File cũ sẽ bị ghi đè khi có video mới.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.Yes,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        for card in cards:
            card.set_selected(False)
        self.runner.enqueue([card.job for card in cards], allow_resubmit=True)
        self._update_selection()

    def _stop(self) -> None:
        self.runner.stop()
        self._sync_controls()
        for job in self.jobs:
            self._refresh_row(job)

    def _open_output_dir(self) -> None:
        if self.csv_path is None:
            return
        folder = output_dir_for_csv(self.csv_path)
        folder.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))

    def _open_video(self, job: VideoJob) -> None:
        if job.path and Path(job.path).is_file():
            QDesktopServices.openUrl(QUrl.fromLocalFile(job.path))

    def _sync_controls(self) -> None:
        running = self.runner.running
        has_pending = bool(self.jobs) and bool(self._pending_jobs())
        self.start_btn.setEnabled(not running and has_pending)
        self.start_btn.setText("Đang tạo..." if running else "Bắt đầu tạo")
        self.stop_btn.setEnabled(running and not self.runner.stopping)
        self.stop_btn.setText("Đang dừng..." if self.runner.stopping else "Dừng")
        self.csv_btn.setEnabled(not running)
        self.mode_combo.setEnabled(not running)
        self.open_dir_btn.setEnabled(self.csv_path is not None)
