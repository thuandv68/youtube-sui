"""Trang "Tạo video VEO3": danh sách + cấu hình bên trái, card kết quả bên phải."""

from __future__ import annotations

import time
from datetime import datetime
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QIcon
from PySide6.QtWidgets import (
    QAbstractItemView,
    QAbstractSpinBox,
    QButtonGroup,
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMenu,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QSplitter,
    QTableWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from app.paths import app_icon_path
from features.generation.application.video_backend import (
    BACKEND_ERROR,
    BACKEND_LOADING,
    BACKEND_NOT_LOGGED_IN,
    BACKEND_READY,
    BACKEND_UNAVAILABLE,
)
from features.generation.application.video_runner import (
    COOLDOWN_STEPS_MIN,
    LOST_JOB_MESSAGE,
    RESUBMIT_BLOCKED_MESSAGE,
    VideoRunner,
    mark_lost_jobs,
)
from features.generation.domain.models import (
    JOB_DONE,
    JOB_DOWNLOADING,
    JOB_ERROR,
    JOB_GENERATING,
    JOB_PENDING,
    MAX_DELAY_SEC,
    MODEL_SPECS,
    GenerationFeatures,
    VideoJob,
    VideoSettings,
    estimate_credits,
    model_spec,
)
from features.generation.project.csv_loader import VideoCsvError, load_veo3_jobs, output_dir_for_csv
from features.generation.project.job_store import (
    clear_queue,
    load_generation_features,
    load_generation_settings,
    load_queue,
    save_generation_features,
    save_generation_settings,
)
from features.generation.ui.video_card import FrameGrabber, VideoCard
from ui.widgets.csv_dialog import choose_csv_file

PANEL_BG = "#0c1422"
FIELD_STYLE = "background:#0f1726; border:1px solid #27364d; border-radius:8px; color:#f7f9ff; padding:6px 9px;"
LABEL_STYLE = "background:transparent; color:#6f7c91; font-size:11px;"
BUTTON_STYLE = (
    "QPushButton { background:#1d2a3d; border:1px solid #34445e; border-radius:8px; color:#f7f9ff; padding:7px 13px; font-weight:600; }"
    "QPushButton:hover { background:#26364e; }"
    "QPushButton:disabled { background:#172235; color:#6f7c91; border:1px solid #26364d; }"
)
STATUS_TEXT = {
    JOB_PENDING: ("Chờ", "#6f7c91"),
    JOB_GENERATING: ("", "#a78bfa"),
    JOB_DOWNLOADING: ("Tải về", "#a78bfa"),
    JOB_DONE: ("✓ Xong", "#4ade80"),
    JOB_ERROR: ("Lỗi", "#f87171"),
}
BACKEND_COLORS = {
    BACKEND_READY: "#4ade80",
    BACKEND_LOADING: "#facc15",
    BACKEND_ERROR: "#f87171",
    BACKEND_NOT_LOGGED_IN: "#f87171",
    BACKEND_UNAVAILABLE: "#6f7c91",
}
BAR_COLOR = {JOB_DONE: "#4ade80", JOB_ERROR: "#f87171", JOB_GENERATING: "#8b5cf6", JOB_DOWNLOADING: "#8b5cf6"}
ALERT_COLORS = {
    "INFO": ("#0f2236", "#2b5b8a", "#bfdbfe"),
    "WARN": ("#2a1f0b", "#8a6414", "#fde68a"),
    "ERROR": ("#2a1015", "#7f1d1d", "#fecaca"),
}
FEATURE_LABELS = (
    ("queue_persistence", "Lưu và khôi phục hàng đợi"),
    ("auto_cooldown", "Tự nghỉ rồi thử lại khi Flow từ chối"),
)
MOCK_LABEL = "Chế độ test (backend giả lập, không gọi Flow)"
SUPPORTED_MODEL_SPECS = tuple(spec for spec in MODEL_SPECS if spec.display_name == "Veo 3.1 - Lite")
MOCK_WARNING = (
    "Chế độ test: video là file mp4 giả, không gọi Flow và không tốn credit. "
    "File vẫn được ghi vào thư mục output của CSV và dòng CSV được đánh dấu xong, nên hãy dùng CSV test riêng."
)


def _icon(name: str) -> QIcon:
    return QIcon(str(app_icon_path().parent / "tabler" / name))


def _icon_url(name: str) -> str:
    return (app_icon_path().parent / "tabler" / name).as_posix()


class AlertBanner(QFrame):
    """Thông báo cho người dùng (tạm nghỉ vì Flow từ chối, khôi phục hàng đợi, lỗi kết nối)."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("VeoAlert")
        self.kind = ""
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(8)
        top = QHBoxLayout()
        top.setSpacing(10)
        self._layout = layout
        self.text = QLabel("")
        self.text.setWordWrap(True)
        top.addWidget(self.text, 1)
        # Kiểu một dòng (inline=True): nút nằm cùng hàng với chữ, bên phải.
        self.inline_buttons = QHBoxLayout()
        self.inline_buttons.setSpacing(6)
        top.addLayout(self.inline_buttons)
        close = QPushButton("×")
        close.setFixedSize(20, 20)
        close.setToolTip("Ẩn thông báo")
        close.setStyleSheet("QPushButton { background:transparent; border:0; color:#8b9ab3; font-size:15px; }")
        close.clicked.connect(self.dismiss)
        top.addWidget(close, 0, Qt.AlignmentFlag.AlignTop)
        layout.addLayout(top)
        self.buttons = QHBoxLayout()
        self.buttons.setSpacing(8)
        layout.addLayout(self.buttons)
        self.hide()

    def show_message(
        self, kind: str, level: str, text: str, actions: list[tuple[str, Callable[[], None]]] = (),
        *, inline: bool = False, tooltip: str = "",
    ) -> None:
        """`inline=True`: một dòng chữ đậm, nút nằm bên phải cùng hàng (thông báo ngắn); mặc định chữ nhiều dòng,
        nút ở hàng dưới."""
        self.kind = kind
        bg, border, fg = ALERT_COLORS.get(level, ALERT_COLORS["INFO"])
        self.setStyleSheet(f"QFrame#VeoAlert {{ background:{bg}; border:1px solid {border}; border-radius:10px; }}")
        self.setToolTip(tooltip)
        if inline:
            self._layout.setContentsMargins(14, 7, 8, 7)
            self.text.setWordWrap(False)
            self.text.setStyleSheet(
                f"background:transparent; color:{fg}; font-size:12px; font-weight:700; letter-spacing:0.4px;"
            )
        else:
            self._layout.setContentsMargins(12, 10, 12, 10)
            self.text.setWordWrap(True)
            self.text.setStyleSheet(f"background:transparent; color:{fg};")
        self.text.setText(text)
        for box in (self.buttons, self.inline_buttons):
            while box.count():
                item = box.takeAt(0)
                if item.widget() is not None:
                    item.widget().deleteLater()
        for label, handler in actions:
            button = QPushButton(label)
            if inline:
                # Nút nổi theo màu thông báo (viền + chữ cùng màu), gọn trong một hàng.
                button.setStyleSheet(
                    f"QPushButton {{ background:{border}; border:0; border-radius:7px; color:#fffbeb; "
                    "padding:5px 12px; font-size:12px; font-weight:700; }"
                    f"QPushButton:hover {{ background:{fg}; color:{bg}; }}"
                )
                button.setCursor(Qt.CursorShape.PointingHandCursor)
            else:
                button.setStyleSheet(BUTTON_STYLE)
            button.clicked.connect(lambda checked=False, handler=handler: handler())
            (self.inline_buttons if inline else self.buttons).addWidget(button)
        if not inline:
            self.buttons.addStretch(1)
        self.show()

    def hide_kind(self, kind: str) -> None:
        if self.kind == kind:
            self.dismiss()

    def dismiss(self) -> None:
        self.kind = ""
        self.hide()


class VideoGenerationPage(QWidget):
    """Trang tạo video. Chỉ render state và gửi lệnh cho VideoRunner."""

    log_message = Signal(str, str)
    logs_toggle_requested = Signal()
    # Người dùng muốn mở Flow trong trình duyệt của app (cùng profile) để đăng nhập.
    open_flow_requested = Signal()

    def __init__(self, runner: VideoRunner, backend, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.runner = runner
        self.backend = backend
        self.jobs: list[VideoJob] = []
        self.csv_path: Path | None = None
        self.cards: dict[str, VideoCard] = {}
        self._row_widgets: dict[str, tuple[QProgressBar, QLabel, QPushButton]] = {}
        self._loading_settings = False
        self.settings = load_generation_settings()
        self.features = load_generation_features()
        runner.set_options(self.features)
        if self._supports_mock():
            backend.set_mock(self.features.mock_backend)
        self.grabber = FrameGrabber(self)

        self._build()
        self._apply_settings_to_controls()
        self._set_backend_status(backend.state, backend.message)
        if self._is_mock():
            self.alert.show_message("mock", "WARN", MOCK_WARNING)

        runner.job_changed.connect(self._on_job_changed)
        runner.log_message.connect(self.log_message)
        runner.running_changed.connect(self._on_running_changed)
        runner.cooldown_changed.connect(self._on_cooldown_changed)
        runner.alert.connect(lambda level, text: self.alert.show_message("alert", level, text))
        backend.state_changed.connect(self._set_backend_status)

        self._tick = QTimer(self)
        self._tick.setInterval(1000)
        self._tick.timeout.connect(self._refresh_active)
        self._tick.start()
        self._sync_controls()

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
        panel.setObjectName("VeoLeft")
        panel.setStyleSheet(f"QFrame#VeoLeft {{ background:{PANEL_BG}; border:0; }}")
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
        title = QLabel("Danh sách VEO3")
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
        self.table.setColumnWidth(3, 96)
        self.table.verticalHeader().setDefaultSectionSize(34)
        self.table.setStyleSheet(
            "QTableWidget { background:#0f1726; border:1px solid #27364d; border-radius:10px; color:#d6deee; }"
            "QTableWidget::item { border-bottom:1px solid #172338; padding-left:6px; }"
            "QHeaderView::section { background:#111a2a; color:#6f7c91; border:0; border-bottom:1px solid #27364d;"
            " padding:7px 6px; font-size:11px; font-weight:700; }"
        )
        layout.addWidget(self.table, 1)

        layout.addWidget(self._build_config_box())

        self.credit_label = QLabel("")
        self.credit_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.credit_label.setStyleSheet("background:transparent; color:#6f7c91;")
        layout.addWidget(self.credit_label)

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

        backend_row = QHBoxLayout()
        backend_row.setSpacing(6)
        self.backend_dot = QLabel("●")
        backend_row.addStretch(1)
        backend_row.addWidget(self.backend_dot)
        self.backend_label = QLabel("")
        self.backend_label.setWordWrap(True)
        self.backend_label.setStyleSheet("background:transparent; color:#6f7c91; font-size:11px;")
        backend_row.addWidget(self.backend_label)
        self.options_btn = QToolButton()
        self.options_btn.setText("Tùy chọn")
        self.options_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.options_btn.setStyleSheet(
            "QToolButton { background:transparent; border:0; color:#8b9ab3; font-size:11px; text-decoration:underline; }"
            "QToolButton:hover { color:#c4b5fd; } QToolButton::menu-indicator { image:none; }"
        )
        options_menu = QMenu(self.options_btn)
        self.feature_actions = {}
        for name, text in FEATURE_LABELS:
            action = options_menu.addAction(text)
            action.setCheckable(True)
            action.setChecked(bool(getattr(self.features, name)))
            action.toggled.connect(lambda checked, name=name: self._on_feature_toggled(name, checked))
            self.feature_actions[name] = action
        self.mock_action = None
        if self._supports_mock():
            options_menu.addSeparator()
            self.mock_action = options_menu.addAction(MOCK_LABEL)
            self.mock_action.setCheckable(True)
            self.mock_action.setChecked(self._is_mock())
            self.mock_action.toggled.connect(self._on_mock_toggled)
        self.options_btn.setMenu(options_menu)
        backend_row.addWidget(self.options_btn)
        backend_row.addStretch(1)
        layout.addLayout(backend_row)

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

    def _build_config_box(self) -> QWidget:
        box = QFrame()
        box.setObjectName("VeoConfig")
        box.setStyleSheet(
            "QFrame#VeoConfig { background:#111a2a; border:1px solid #27364d; border-radius:10px; }"
            "QComboBox, QSpinBox { " + FIELD_STYLE + " }"
            "QComboBox::drop-down { border:0; width:22px; }"
            "QComboBox::down-arrow { image:url(" + _icon_url("chevron-down.svg") + "); width:12px; height:12px; }"
            "QComboBox:disabled, QSpinBox:disabled { color:#6f7c91; }"
        )
        layout = QVBoxLayout(box)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(4)

        def label(text: str) -> QLabel:
            widget = QLabel(text)
            widget.setStyleSheet(LABEL_STYLE)
            return widget

        self.model_combo = QComboBox()
        for spec in SUPPORTED_MODEL_SPECS:
            self.model_combo.addItem(spec.display_name, spec.display_name)
        layout.addWidget(label("Model"))
        layout.addWidget(self.model_combo)
        layout.addSpacing(10)

        # Thời lượng: nút dàn ngang, thời lượng model không hỗ trợ thì mờ đi.
        layout.addWidget(label("Thời lượng"))
        segment = QFrame()
        segment.setObjectName("VeoDuration")
        segment.setStyleSheet(
            "QFrame#VeoDuration { background:#0f1726; border:1px solid #27364d; border-radius:8px; }"
            "QPushButton { background:transparent; border:1px solid transparent; border-radius:6px; color:#8b9ab3;"
            " font-weight:600; padding:6px 0; }"
            "QPushButton:hover { color:#f7f9ff; }"
            "QPushButton:checked { background:#26364e; border:1px solid #3b4d6b; color:#ffffff; }"
            "QPushButton:disabled { color:#3a475c; }"
        )
        seg_layout = QHBoxLayout(segment)
        seg_layout.setContentsMargins(3, 3, 3, 3)
        seg_layout.setSpacing(3)
        self.duration_group = QButtonGroup(self)
        self.duration_group.setExclusive(True)
        self.duration_buttons: dict[int, QPushButton] = {}
        for dur in sorted({dur for spec in SUPPORTED_MODEL_SPECS for dur in spec.durations}):
            button = QPushButton(f"{dur}s")
            button.setCheckable(True)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            self.duration_group.addButton(button, dur)
            self.duration_buttons[dur] = button
            seg_layout.addWidget(button, 1)
        layout.addWidget(segment)
        layout.addSpacing(10)

        layout.addWidget(label("Nghỉ giữa các video (giây, ngẫu nhiên)"))
        delay_row = QHBoxLayout()
        delay_row.setSpacing(8)
        self.delay_min_spin = QSpinBox()
        self.delay_max_spin = QSpinBox()
        for spin in (self.delay_min_spin, self.delay_max_spin):
            spin.setRange(0, MAX_DELAY_SEC)
            spin.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
            spin.setAlignment(Qt.AlignmentFlag.AlignCenter)
        delay_row.addWidget(label("Từ"))
        delay_row.addWidget(self.delay_min_spin, 1)
        delay_row.addWidget(label("đến"))
        delay_row.addWidget(self.delay_max_spin, 1)
        layout.addLayout(delay_row)

        self.model_combo.currentIndexChanged.connect(self._on_model_changed)
        self.duration_group.idClicked.connect(lambda *_: self._on_config_changed())
        for spin in (self.delay_min_spin, self.delay_max_spin):
            spin.editingFinished.connect(self._on_config_changed)
        return box

    def _build_right(self) -> QWidget:
        panel = QFrame()
        panel.setObjectName("VeoRight")
        panel.setStyleSheet(f"QFrame#VeoRight {{ background:{PANEL_BG}; border:0; }}")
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

    # ================= cấu hình =================

    def _apply_settings_to_controls(self) -> None:
        self._loading_settings = True
        index = self.model_combo.findData(self.settings.model)
        self.model_combo.setCurrentIndex(max(0, index))
        self.settings = VideoSettings(
            model=self.model_combo.currentData(),
            duration=self.settings.duration,
            delay_min=self.settings.delay_min,
            delay_max=self.settings.delay_max,
        ).normalized()
        self._fill_model_options()
        self.delay_min_spin.setValue(self.settings.delay_min)
        self.delay_max_spin.setValue(self.settings.delay_max)
        self._loading_settings = False
        self._update_credit()

    def _fill_model_options(self) -> None:
        spec = model_spec(self.model_combo.currentData())
        for dur, button in self.duration_buttons.items():
            button.setEnabled(dur in spec.durations and not self.runner.running)
        wanted = VideoSettings(spec.display_name, self.settings.duration).normalized().duration
        self.duration_buttons[wanted].setChecked(True)

    def _on_model_changed(self) -> None:
        self._fill_model_options()
        self._on_config_changed()

    def _on_config_changed(self) -> None:
        if self._loading_settings:
            return
        self.settings = VideoSettings(
            model=self.model_combo.currentData(),
            duration=int(self.duration_group.checkedId()),
            delay_min=self.delay_min_spin.value(),
            delay_max=self.delay_max_spin.value(),
        ).normalized()
        # Nhập "từ" lớn hơn "đến" thì hiển thị lại theo giá trị đã sắp xếp.
        self.delay_min_spin.setValue(self.settings.delay_min)
        self.delay_max_spin.setValue(self.settings.delay_max)
        save_generation_settings(self.settings)
        # Khoảng nghỉ đổi được cả khi đang chạy, áp dụng từ lần nghỉ kế tiếp.
        self.runner.update_delay(self.settings.delay_min, self.settings.delay_max)
        self._update_credit()

    def _on_feature_toggled(self, name: str, checked: bool) -> None:
        values = dict(vars(self.features))
        values[name] = checked
        self.features = GenerationFeatures(**values)
        save_generation_features(self.features)
        self.runner.set_options(self.features)
        label = dict(FEATURE_LABELS)[name]
        self.runner.record("INFO", f"{'Bật' if checked else 'Tắt'}: {label}.")

    def _supports_mock(self) -> bool:
        return bool(getattr(self.backend, "supports_mock", False))

    def _is_mock(self) -> bool:
        return bool(getattr(self.backend, "is_mock", False))

    def _on_mock_toggled(self, checked: bool) -> None:
        if checked == self._is_mock():
            return
        if self.runner.running:
            QMessageBox.information(self, MOCK_LABEL, "Đang tạo video. Dừng hàng đợi rồi mới đổi chế độ test.")
            self._set_mock_checked(self._is_mock())
            return
        if checked:
            answer = QMessageBox.question(
                self, MOCK_LABEL, MOCK_WARNING + "\n\nBật chế độ test?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                self._set_mock_checked(False)
                return
        self.backend.set_mock(checked)
        self.features = GenerationFeatures(**{**vars(self.features), "mock_backend": checked})
        save_generation_features(self.features)
        self.runner.set_options(self.features)
        self.runner.record("WARN" if checked else "INFO", f"{'Bật' if checked else 'Tắt'}: {MOCK_LABEL}.")
        if checked:
            self.alert.show_message("mock", "WARN", MOCK_WARNING)
        else:
            self.alert.hide_kind("mock")

    def _set_mock_checked(self, checked: bool) -> None:
        if self.mock_action is not None:
            self.mock_action.blockSignals(True)
            self.mock_action.setChecked(checked)
            self.mock_action.blockSignals(False)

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
        lost = mark_lost_jobs(jobs, self.csv_path)
        self.jobs = jobs
        self.runner.set_project(self.csv_path)
        done = sum(1 for job in jobs if job.status == JOB_DONE)
        self.runner.record(
            "INFO", f"CSV VEO3: {len(jobs)} dòng veo3, {done} đã xong, {len(self._pending_jobs())} chưa tạo."
        )
        if lost:
            names = ", ".join(job.asset_id for job in jobs if job.status == JOB_ERROR)
            self.runner.record("WARN", f"{lost} video lần trước bị ngắt khi đang tạo ({names}); kiểm tra Gallery Flow trước khi tạo lại.")
        self._populate_table()
        self._rebuild_cards()
        self.alert.dismiss()
        self._offer_restore_queue()
        self._sync_controls()

    def _offer_restore_queue(self) -> None:
        """Hàng đợi còn lưu từ phiên trước (app bị đóng/crash): hỏi người dùng có chạy tiếp không."""
        if self.csv_path is None or not self.features.queue_persistence:
            return
        saved = load_queue(self.csv_path)
        if not saved:
            return
        by_id = {job.asset_id: job for job in self.jobs}
        restorable = [by_id[a] for a in saved["asset_ids"] if a in by_id and by_id[a].status == JOB_PENDING]
        if not restorable:
            clear_queue(self.csv_path)
            return
        saved_at = datetime.fromtimestamp(float(saved.get("saved_at") or 0)).strftime("%H:%M %d/%m")
        waiting = (
            " Phiên trước đang tạm nghỉ vì Flow từ chối; video đầu tiên sẽ là video thử."
            if saved.get("cooling_down") else ""
        )
        self.runner.record("INFO", f"Có hàng đợi lưu lúc {saved_at}: {len(restorable)} video chưa gửi.{waiting}")

        def restore() -> None:
            self._restore_queue(saved, restorable)

        def discard() -> None:
            if self.csv_path is not None:
                clear_queue(self.csv_path)
            self.alert.dismiss()

        self.alert.show_message(
            "restore", "INFO",
            f"Hàng đợi chưa xong từ phiên trước (lưu lúc {saved_at}): {len(restorable)} video.{waiting}",
            [("Khôi phục hàng đợi", restore), ("Bỏ", discard)],
        )

    def _restore_queue(self, saved: dict, jobs: list[VideoJob]) -> None:
        if self.runner.running:
            return
        jobs = [job for job in jobs if job.status == JOB_PENDING]
        if not jobs:
            self.alert.dismiss()
            return
        self.settings = saved["settings"]
        self._apply_settings_to_controls()
        if not self._backend_usable() or not self._confirm_credit(len(jobs), "Khôi phục hàng đợi"):
            return
        save_generation_settings(self.settings)
        self.alert.dismiss()
        self.runner.enqueue(jobs, self.settings, probe_first=bool(saved.get("cooling_down")))

    # ================= bảng =================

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
            self._row_widgets[job.asset_id + f"#{job.row_number}"] = (bar, status, retry)
            self._refresh_row(job)
        self._update_summary()

    def _row_key(self, job: VideoJob) -> str:
        return job.asset_id + f"#{job.row_number}"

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
            text = f"Thử · {progress}%" if self.runner.is_probe(job) else f"{progress}%"
        elif job.status == JOB_PENDING and self.runner.is_queued(job):
            if self.runner.cooling_down:
                text, fg = "Chờ thử lại", "#facc15"
            else:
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
        """Tiến độ chung: số video xong, video đang tạo (% ước tính), số video còn chờ gửi."""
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
                parts.append(f"đang tạo {job.asset_id} ({state})")
        queued = self.runner.queued_count()
        if queued:
            parts.append(f"{queued} chờ gửi")
        if self.runner.cooling_down:
            parts.append(f"tạm nghỉ, thử lại lúc {self._cooldown_at()}")
        elif self.runner.stopping:
            parts.append("đang dừng")
        self.progress_label.setText(" · ".join(parts))

    # ================= card =================

    def _rebuild_cards(self) -> None:
        """Card chỉ hiển thị video tạo trong phiên này; video xong từ trước chỉ đánh dấu trong bảng."""
        for card in self.cards.values():
            card.setParent(None)
            card.deleteLater()
        self.cards.clear()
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
        # Trừ sẵn lề lưới và thanh cuộn dọc để cột cuối không bị che khi danh sách dài ra.
        scrollbar = self.scroll.verticalScrollBar().sizeHint().width()
        available = max(260, self.scroll.width() - scrollbar - 16)
        columns = max(1, min(4, (available + 14) // (260 + 14)))
        width = int((available - (columns - 1) * 14) / columns)
        for position, card in enumerate(visible):
            card.set_width(width)
            self.grid.addWidget(card, position // columns, position % columns)
            card.show()

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        QTimer.singleShot(0, self._relayout_cards)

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
            self._ensure_card(job).refresh()
            if new_card:
                self._relayout_cards()
        self._update_summary()
        self._update_selection()
        self._update_credit()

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

    def _cooldown_at(self) -> str:
        return datetime.fromtimestamp(self.runner.cooldown_until).strftime("%H:%M") if self.runner.cooldown_until else "--:--"

    def _on_cooldown_changed(self, waiting: bool, reason: str) -> None:
        if waiting:
            self.alert.show_message(
                "cooldown", "WARN",
                f"Flow báo: {reason}. App tạm nghỉ (lần {self.runner.cooldown_attempt}/{len(COOLDOWN_STEPS_MIN)}), "
                f"{self._cooldown_at()} tự gửi thử 1 video; thành công thì chạy tiếp. "
                "Video đang tạo vẫn được chờ và tải về.\n"
                "Không cần thao tác gì. Bấm \"Thử ngay\" nếu muốn thử sớm.",
                [("Thử ngay", self._retry_now)],
            )
        else:
            self.alert.hide_kind("cooldown")
        self._sync_controls()
        for job in self.jobs:
            self._refresh_row(job)
        self._update_progress()

    def _retry_now(self) -> None:
        self.alert.hide_kind("cooldown")
        self.runner.retry_now()
        for job in self.jobs:
            self._refresh_row(job)

    def _on_running_changed(self, running: bool) -> None:
        self._sync_controls()
        self._update_progress()
        for job in self.jobs:
            self._refresh_row(job)
        if not running:
            done = sum(1 for job in self.jobs if job.status == JOB_DONE)
            self.runner.record("INFO", f"VEO3: {done}/{len(self.jobs)} video đã có.")

    def _set_backend_status(self, state: str, message: str) -> None:
        color = BACKEND_COLORS.get(state, "#6f7c91")
        if self._is_mock():
            color = "#f59e0b"
            message = f"CHẾ ĐỘ TEST · {message}"
        self.backend_dot.setStyleSheet(f"background:transparent; color:{color}; font-size:10px;")
        self.backend_label.setText(message or "Chưa kết nối cơ chế tạo video")
        self.backend_label.setToolTip(message)
        self._sync_controls()
        if state == BACKEND_NOT_LOGGED_IN:
            self.alert.show_message(
                "login", "ERROR", "Chưa đăng nhập Google Flow trong app. Đăng nhập rồi bấm Bắt đầu tạo lại.",
                [("Mở Flow", self.open_flow_requested.emit)],
            )
        elif state == BACKEND_READY:
            self.alert.hide_kind("login")

    # ================= lệnh =================

    def _pending_jobs(self) -> list[VideoJob]:
        """Các dòng chưa tạo theo thứ tự CSV: bấm Bắt đầu sẽ tạo tiếp từ dòng chưa xong đầu tiên."""
        return [job for job in self.jobs if job.status == JOB_PENDING]

    def _update_credit(self) -> None:
        count = len(self._pending_jobs()) if self.jobs else 0
        credits = estimate_credits(count, self.settings)
        self.credit_label.setText(f"{count} video · ước tính {credits} credit" if self.jobs else "")
        self._sync_controls()

    def _backend_usable(self) -> bool:
        """Có cơ chế tạo video không; không có thì báo người dùng và không gửi gì."""
        if self.backend.can_generate:
            return True
        QMessageBox.information(self, "Chưa tạo được video", self.backend.message)
        return False

    def _confirm_credit(self, count: int, title: str, warning: str = "") -> bool:
        if self._is_mock():
            answer = QMessageBox.question(
                self, f"{title} (chế độ test)", f"Tạo {count} video giả.\n\n{MOCK_WARNING}\n\nTiếp tục?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.Yes,
            )
            return answer == QMessageBox.StandardButton.Yes
        credits = estimate_credits(count, self.settings)
        answer = QMessageBox.question(
            self,
            title,
            (warning + "\n\n" if warning else "")
            + f"Tạo {count} video bằng {self.settings.model} ({self.settings.resolution}, {self.settings.duration}s, "
            f"nghỉ {self.settings.delay_min}-{self.settings.delay_max}s giữa các video).\n"
            f"Ước tính {credits} credit. Tiếp tục?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.Yes,
        )
        return answer == QMessageBox.StandardButton.Yes

    def _start_all(self) -> None:
        # Ô "nghỉ" vừa gõ mà chưa rời ô thì chưa lưu: đọc lại toàn bộ ô cấu hình trước khi chạy.
        self._on_config_changed()
        jobs = self._pending_jobs()
        if not jobs or not self._backend_usable() or not self._confirm_credit(len(jobs), "Bắt đầu tạo video"):
            return
        save_generation_settings(self.settings)
        self.runner.enqueue(jobs, self.settings)

    def _retry_job(self, job: VideoJob) -> None:
        if job.is_active or self.runner.is_queued(job) or not self._backend_usable():
            return
        warning = ""
        if job.error in (LOST_JOB_MESSAGE, RESUBMIT_BLOCKED_MESSAGE) or job.error.startswith("Quá thời gian"):
            warning = (
                f"{job.asset_id} đã được gửi đi trước đó và app chưa nhận được video. "
                "Hãy kiểm tra Gallery Flow trước; tạo lại có thể tốn credit hai lần."
            )
        if not self._confirm_credit(1, f"Tạo lại {job.asset_id}", warning):
            return
        self.runner.enqueue([job], self.settings, allow_resubmit=True)

    def _regenerate_selected(self) -> None:
        cards = [card for card in self.cards.values() if card.is_selected()]
        if not cards or not self._backend_usable() or not self._confirm_credit(len(cards), "Tạo lại video đã chọn"):
            return
        for card in cards:
            card.set_selected(False)
        self.runner.enqueue([card.job for card in cards], self.settings, allow_resubmit=True)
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
        if not hasattr(self, "start_btn"):
            return
        running = self.runner.running
        has_pending = bool(self.jobs) and bool(self._pending_jobs())
        self.start_btn.setEnabled(not running and has_pending and bool(self.backend.can_generate))
        if running and self.runner.cooling_down:
            self.start_btn.setText("Đang tạm nghỉ...")
        else:
            self.start_btn.setText("Đang tạo..." if running else "Bắt đầu tạo")
        self.stop_btn.setEnabled(running and not self.runner.stopping)
        self.stop_btn.setText("Đang dừng..." if self.runner.stopping else "Dừng")
        for widget in (self.csv_btn, self.model_combo):
            widget.setEnabled(not running)
        spec = model_spec(self.settings.model)
        for dur, button in self.duration_buttons.items():
            button.setEnabled(not running and dur in spec.durations)
        self.open_dir_btn.setEnabled(self.csv_path is not None)
