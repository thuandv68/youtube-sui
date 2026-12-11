"""Trang Settings nhúng trong app shell."""

from __future__ import annotations

import json

from PySide6.QtCore import QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QIcon
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkProxy, QNetworkReply, QNetworkRequest
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from features.footage.ai.codex_auth_controller import CodexAuthController
from features.footage.ai.codex_cli_client import resolve_codex_cli_path
from features.footage.ai.model_catalog import (
    AI_ENGINE_API,
    AI_ENGINE_CODEX_CLI,
    CODEX_MODEL_OPTIONS,
    CODEX_REASONING_OPTIONS,
    OPENAI_MODEL_BADGES,
    OPENAI_MODEL_OPTIONS,
)
from app.paths import chevron_down_icon_path, login_icon_path, logout_icon_path
from app.settings_service import AppSettings, normalize_settings
from providers.stock.envato.search_url_builder import is_valid_search_url_template
from ui.theme import APP_STYLE_SHEET, MUTED_LABEL_STYLE
from ui.widgets.settings_widgets import (
    LargeCheckBox,
    MODEL_BADGE_NOTE_ROLE,
    MODEL_BADGE_ROLE,
    ModelOptionDelegate,
    SettingsNavButton,
)


ZOOM_OPTIONS = {
    "25%": 0.25,
    "33%": 0.33,
    "40%": 0.40,
    "50%": 0.50,
    "67%": 0.67,
    "80%": 0.80,
    "100%": 1.0,
}


CODEX_AUTH_CHIP_COLORS = {
    "success": ("#052e1a", "#4ade80", "#166534"),
    "error": ("#3a1115", "#f87171", "#7f1d1d"),
    "neutral": ("#0b1423", "#93c5fd", "#2a3e5d"),
}


def codex_auth_chip_style(kind: str) -> str:
    bg, fg, border = CODEX_AUTH_CHIP_COLORS.get(kind, CODEX_AUTH_CHIP_COLORS["neutral"])
    return f"background:{bg}; color:{fg}; border:1px solid {border}; border-radius:5px; padding:4px 8px; font-weight:700;"


def combo_arrow_style() -> str:
    """Style riêng cho mũi tên combobox (path ảnh phải chèn động, không để trong hằng số string)."""
    arrow = chevron_down_icon_path().as_posix()
    return f'QComboBox::down-arrow {{ image: url("{arrow}"); }}'


SETTINGS_PAGE_STYLE = """
QWidget#SettingsPanel {
    background: #0e1624;
}
QLabel {
    background: transparent;
}
QLineEdit, QComboBox, QSpinBox {
    min-height: 21px;
    padding: 6px 8px;
}
QComboBox QAbstractItemView {
    background: #0f1726;
    border: 1px solid #34445e;
    selection-background-color: #223550;
    selection-color: #f7f9ff;
    color: #d6deee;
    outline: 0;
}
QComboBox QAbstractItemView::item {
    padding: 6px 10px;
    min-height: 24px;
}
QComboBox {
    padding-right: 28px;
}
QComboBox::drop-down {
    subcontrol-origin: padding;
    subcontrol-position: top right;
    width: 26px;
    border-left: 1px solid #34445e;
    border-top-right-radius: 6px;
    border-bottom-right-radius: 6px;
}
QComboBox::down-arrow {
    width: 12px;
    height: 12px;
}
QCheckBox {
    background: transparent;
}
QCheckBox#LargeCheckBox {
    spacing: 8px;
    color: #f7f9ff;
    font-size: 13px;
    font-weight: 600;
}
QFrame#SettingsContent {
    background: #0f1726;
    border: 1px solid #2b3a52;
    border-radius: 8px;
}
QFrame#SettingsSidebar {
    background: #0d1523;
    border-right: 1px solid #2b3a52;
}
QGroupBox#SettingsPageBlock {
    background: #162235;
    border: 1px solid #2b3a52;
    border-radius: 8px;
    margin-top: 12px;
    padding: 12px 14px 12px 14px;
    color: #8b5cf6;
    font-weight: 800;
}
QGroupBox#SettingsPageBlock::title {
    subcontrol-origin: margin;
    left: 14px;
    padding: 0 6px;
}
QPushButton#SettingsNavButton {
    background: transparent;
    border: 0;
    border-left: 3px solid transparent;
    border-radius: 5px;
    color: #d6deee;
    font-size: 14px;
    font-weight: 500;
    padding: 0 12px 0 16px;
    text-align: left;
}
QPushButton#SettingsNavButton:hover {
    background: #17243a;
}
QPushButton#SettingsNavButton:checked {
    background: #252d43;
    border-left: 3px solid #8b5cf6;
    color: #f7f9ff;
}
QPushButton#CheckProxyButton {
    min-width: 110px;
    padding: 7px 12px;
}
"""


class SettingsPage(QWidget):
    """Trang chỉnh settings, gom theo nhóm trong vùng nội dung chính."""

    save_requested = Signal()
    reset_requested = Signal()
    browser_cache_clear_requested = Signal()

    def __init__(self, settings: AppSettings, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("SettingsPanel")
        self.setStyleSheet(APP_STYLE_SHEET + SETTINGS_PAGE_STYLE + combo_arrow_style())
        self.nav_buttons: list[QPushButton] = []
        self._syncing_proxy_bundle = False
        self._proxy_check_manager: QNetworkAccessManager | None = None
        self._proxy_check_reply: QNetworkReply | None = None
        self._proxy_check_timer: QTimer | None = None
        self._proxy_check_timed_out = False
        self._codex_auth = CodexAuthController(self)
        self._codex_auth.state_changed.connect(self._apply_codex_auth_state)
        self._codex_auth_state = "unknown"
        self._codex_login_icon = QIcon(str(login_icon_path()))
        self._codex_logout_icon = QIcon(str(logout_icon_path()))
        self._api_engine_widgets: list[QWidget] = []
        self._codex_engine_widgets: list[QWidget] = []
        self._build()
        self.load_settings(settings)

    def settings(self) -> AppSettings:
        """Trả về settings đã chuẩn hóa từ UI."""
        zoom_label = self.zoom_combo.currentText()
        return normalize_settings(
            AppSettings(
                top_results_per_query=self.top_results_spin.value(),
                browser_zoom=ZOOM_OPTIONS.get(zoom_label, 0.25),
                search_url_template=self.search_url_edit.text().strip(),
                photo_search_url_template=self.photo_search_url_edit.text().strip(),
                pexels_api_key=self.pexels_api_key_edit.toPlainText().strip(),
                pixabay_api_key=self.pixabay_api_key_edit.text().strip(),
                dvids_api_key=self.dvids_api_key_edit.text().strip(),
                auto_download_results=self.auto_download_check.isChecked(),
                save_downloads_to_database=self.save_database_check.isChecked(),
                video_size_limit_enabled=self.video_size_limit_check.isChecked(),
                video_max_size_mb=self.video_max_size_spin.value(),
                proxy_socks5_enabled=self.proxy_socks5_check.isChecked(),
                proxy_host=self.proxy_host_edit.text().strip(),
                proxy_port=self.proxy_port_spin.value(),
                proxy_username=self.proxy_username_edit.text().strip(),
                proxy_password=self.proxy_password_edit.text().strip(),
                ai_scoring_enabled=self.ai_scoring_check.isChecked(),
                ai_thumbnail_scoring_enabled=self.ai_thumbnail_scoring_check.isChecked(),
                ai_engine=str(self.ai_engine_combo.currentData() or AI_ENGINE_API),
                openai_api_key=self.openai_api_key_edit.text().strip(),
                openai_model=str(self.openai_model_combo.currentData() or self.openai_model_combo.currentText()).strip(),
                codex_model=str(self.codex_model_combo.currentData() or self.codex_model_combo.currentText()).strip(),
                codex_reasoning_effort=str(self.codex_reasoning_combo.currentData() or "medium"),
                ai_retry_enabled=self.ai_retry_check.isChecked(),
                ai_retry_attempts=self.ai_retry_spin.value(),
            )
        )

    def _build(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        content_frame = QFrame()
        content_frame.setObjectName("SettingsContent")
        content_layout = QHBoxLayout(content_frame)
        content_layout.setContentsMargins(0, 0, 0, 0)
        content_layout.setSpacing(0)

        sidebar = self._build_sidebar()
        self.pages = QStackedWidget()
        self.pages.addWidget(self._build_envato_page())
        self.pages.addWidget(self._build_proxy_page())
        self.pages.addWidget(self._build_ai_page())
        self.pages.addWidget(self._build_download_page())
        self.pages.addWidget(self._build_browser_page())

        content_layout.addWidget(sidebar)
        content_layout.addWidget(self.pages, 1)

        root.addWidget(content_frame, 1)
        root.addLayout(self._build_button_row())
        self._select_page(0)

    def _build_sidebar(self) -> QFrame:
        sidebar = QFrame()
        sidebar.setObjectName("SettingsSidebar")
        sidebar.setFixedWidth(200)
        layout = QVBoxLayout(sidebar)
        layout.setContentsMargins(14, 16, 10, 16)
        layout.setSpacing(8)

        items = (
            ("Nguồn", "envato", "#38bdf8"),
            ("Proxy", "proxy", "#a78bfa"),
            ("Chấm điểm AI", "ai", "#f472b6"),
            ("Tải về", "download", "#22c55e"),
            ("Trình duyệt", "envato", "#38bdf8"),
        )
        for index, (text, icon_kind, color) in enumerate(items):
            button = SettingsNavButton(text, icon_kind, color)
            button.setObjectName("SettingsNavButton")
            button.clicked.connect(lambda checked=False, page=index: self._select_page(page))
            layout.addWidget(button)
            self.nav_buttons.append(button)

        layout.addStretch(1)
        return sidebar

    def _build_envato_page(self) -> QWidget:
        page, block_layout = self._create_page("Nguồn")
        block_layout.addWidget(self._create_section_label("Envato"))

        envato_grid = QGridLayout()
        envato_grid.setColumnStretch(0, 0)
        envato_grid.setColumnStretch(1, 2)
        envato_grid.setColumnStretch(2, 0)
        envato_grid.setColumnStretch(3, 2)
        envato_grid.setHorizontalSpacing(14)
        envato_grid.setVerticalSpacing(12)

        self.top_results_spin = QSpinBox()
        self.top_results_spin.setRange(1, 50)
        self.top_results_spin.setMinimumWidth(120)
        envato_grid.addWidget(QLabel("Số candidate/query"), 0, 0)
        envato_grid.addWidget(self.top_results_spin, 0, 1)

        self.zoom_combo = QComboBox()
        self.zoom_combo.addItems(list(ZOOM_OPTIONS.keys()))
        self.zoom_combo.setMinimumWidth(110)
        envato_grid.addWidget(QLabel("Thu phóng"), 0, 2)
        envato_grid.addWidget(self.zoom_combo, 0, 3)

        self.search_url_edit = QLineEdit()
        self.search_url_edit.setPlaceholderText("Paste URL search Envato đã chọn filter")
        envato_grid.addWidget(QLabel("URL mẫu video"), 1, 0)
        envato_grid.addWidget(self.search_url_edit, 1, 1, 1, 3)

        self.photo_search_url_edit = QLineEdit()
        self.photo_search_url_edit.setPlaceholderText("Paste URL search photo Envato đã chọn filter")
        envato_grid.addWidget(QLabel("URL mẫu ảnh"), 2, 0)
        envato_grid.addWidget(self.photo_search_url_edit, 2, 1, 1, 3)

        block_layout.addLayout(envato_grid)

        provider_grid = QGridLayout()
        provider_grid.setColumnStretch(0, 0)
        provider_grid.setColumnStretch(1, 1)
        provider_grid.setHorizontalSpacing(14)
        provider_grid.setVerticalSpacing(10)

        self.pexels_api_key_edit = QPlainTextEdit()
        self.pexels_api_key_edit.setPlaceholderText("Mỗi dòng 1 Pexels API key")
        self.pexels_api_key_edit.setFixedHeight(78)
        self.pexels_api_key_edit.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        pexels_hint = QLabel("Mỗi dòng 1 key. Hết hạn mức key nào, app tự chuyển sang key kế tiếp.")
        pexels_hint.setStyleSheet(MUTED_LABEL_STYLE)
        provider_grid.addWidget(self._create_section_label("Pexels"), 0, 0, Qt.AlignmentFlag.AlignTop)
        provider_grid.addWidget(self.pexels_api_key_edit, 0, 1)
        provider_grid.addWidget(pexels_hint, 1, 1)

        self.pixabay_api_key_edit = QLineEdit()
        self.pixabay_api_key_edit.setPlaceholderText("API key Pixabay")
        self.pixabay_api_key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        provider_grid.addWidget(self._create_section_label("Pixabay"), 2, 0)
        provider_grid.addWidget(self.pixabay_api_key_edit, 2, 1)

        self.dvids_api_key_edit = QLineEdit()
        self.dvids_api_key_edit.setPlaceholderText("API key DVIDS Hub")
        self.dvids_api_key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        provider_grid.addWidget(self._create_section_label("DVIDS Hub"), 3, 0)
        provider_grid.addWidget(self.dvids_api_key_edit, 3, 1)
        block_layout.addLayout(provider_grid)
        return page

    def _build_proxy_page(self) -> QWidget:
        page, block_layout = self._create_page("Proxy SOCKS5")
        proxy_grid = QGridLayout()
        proxy_grid.setColumnStretch(0, 0)
        proxy_grid.setColumnStretch(1, 2)
        proxy_grid.setColumnStretch(2, 0)
        proxy_grid.setColumnStretch(3, 2)
        proxy_grid.setHorizontalSpacing(14)
        proxy_grid.setVerticalSpacing(12)

        self.proxy_socks5_check = self._create_large_checkbox("Chạy qua proxy SOCKS5")
        self.proxy_socks5_check.toggled.connect(self._sync_proxy_inputs_enabled)
        proxy_grid.addWidget(self.proxy_socks5_check, 0, 0, 1, 4)

        self.proxy_host_edit = QLineEdit()
        self.proxy_host_edit.setPlaceholderText("45.153.20.230")
        self.proxy_host_edit.textChanged.connect(self._maybe_split_proxy_bundle)
        proxy_grid.addWidget(QLabel("Host"), 1, 0)
        proxy_grid.addWidget(self.proxy_host_edit, 1, 1)

        self.proxy_port_spin = QSpinBox()
        self.proxy_port_spin.setRange(0, 65535)
        self.proxy_port_spin.setSpecialValueText("")
        self.proxy_port_spin.setMinimumWidth(110)
        proxy_grid.addWidget(QLabel("Port"), 1, 2)
        proxy_grid.addWidget(self.proxy_port_spin, 1, 3)

        self.proxy_username_edit = QLineEdit()
        self.proxy_username_edit.setPlaceholderText("Tên đăng nhập")
        proxy_grid.addWidget(QLabel("Tên đăng nhập"), 2, 0)
        proxy_grid.addWidget(self.proxy_username_edit, 2, 1)

        self.proxy_password_edit = QLineEdit()
        self.proxy_password_edit.setPlaceholderText("Mật khẩu")
        self.proxy_password_edit.setEchoMode(QLineEdit.EchoMode.Password)
        proxy_grid.addWidget(QLabel("Mật khẩu"), 2, 2)
        proxy_grid.addWidget(self.proxy_password_edit, 2, 3)

        proxy_hint = QLabel("Proxy chỉ nên dùng IP cố định, tin cậy. Sau khi đổi proxy, nên restart app để áp dụng ổn định.")
        proxy_hint.setWordWrap(True)
        proxy_hint.setStyleSheet(MUTED_LABEL_STYLE)
        proxy_grid.addWidget(proxy_hint, 3, 1, 1, 3)

        self.check_proxy_btn = QPushButton("Kiểm tra proxy")
        self.check_proxy_btn.setObjectName("CheckProxyButton")
        self.check_proxy_btn.clicked.connect(self._check_proxy_status)
        self.proxy_status_label = QLabel("Chưa kiểm tra proxy.")
        self.proxy_status_label.setStyleSheet(MUTED_LABEL_STYLE)
        proxy_grid.addWidget(self.check_proxy_btn, 4, 1, alignment=Qt.AlignmentFlag.AlignLeft)
        proxy_grid.addWidget(self.proxy_status_label, 4, 2, 1, 2)
        block_layout.addLayout(proxy_grid)
        return page

    def _build_ai_page(self) -> QWidget:
        page, block_layout = self._create_page("Chấm điểm AI")

        self.ai_scoring_check = self._create_large_checkbox("Bật AI scoring")
        block_layout.addWidget(self.ai_scoring_check)

        ai_hint = QLabel("Nếu tắt AI, app dùng rule-based scoring local.")
        ai_hint.setWordWrap(True)
        ai_hint.setStyleSheet(MUTED_LABEL_STYLE)
        block_layout.addWidget(ai_hint)

        engine_grid = QGridLayout()
        engine_grid.setHorizontalSpacing(14)
        engine_grid.setVerticalSpacing(8)
        engine_grid.setColumnStretch(0, 0)
        engine_grid.setColumnStretch(1, 2)
        engine_grid.setColumnStretch(2, 1)

        engine_label = QLabel("Engine AI")
        self.ai_engine_combo = QComboBox()
        self.ai_engine_combo.addItem("OpenAI API", AI_ENGINE_API)
        self.ai_engine_combo.addItem("Codex CLI", AI_ENGINE_CODEX_CLI)
        self.ai_engine_combo.setMinimumWidth(150)
        self.ai_engine_combo.currentIndexChanged.connect(self._sync_ai_engine_fields)
        engine_grid.addWidget(engine_label, 0, 0)
        engine_grid.addWidget(self.ai_engine_combo, 1, 0)

        self._build_ai_api_fields(engine_grid)
        self._build_ai_codex_fields(engine_grid)
        block_layout.addLayout(engine_grid)

        self.ai_thumbnail_scoring_check = self._create_large_checkbox("Chấm điểm thumbnail (tốn thêm chi phí khoảng gấp 5 lần)")
        self.ai_thumbnail_scoring_hint = QLabel("Khi bật, OpenAI API sẽ xem thumbnail candidate với detail=low. Khi tắt, AI scoring chỉ dùng text id/title để tiết kiệm chi phí.")
        self.ai_thumbnail_scoring_hint.setWordWrap(True)
        self.ai_thumbnail_scoring_hint.setStyleSheet(MUTED_LABEL_STYLE)
        block_layout.addWidget(self.ai_thumbnail_scoring_check)
        block_layout.addWidget(self.ai_thumbnail_scoring_hint)

        block_layout.addLayout(self._build_ai_codex_status_row())
        self._sync_ai_engine_fields(self.ai_engine_combo.currentIndex())

        retry_row = QHBoxLayout()
        retry_row.setSpacing(14)
        self.ai_retry_check = self._create_large_checkbox("Retry khi AI lỗi")
        self.ai_retry_check.toggled.connect(self._sync_ai_retry_enabled)
        self.ai_retry_spin = QSpinBox()
        self.ai_retry_spin.setRange(1, 3)
        self.ai_retry_spin.setSuffix(" lần")
        self.ai_retry_spin.setMinimumWidth(120)
        retry_row.addWidget(self.ai_retry_check)
        retry_row.addWidget(self.ai_retry_spin)
        retry_row.addStretch(1)
        block_layout.addLayout(retry_row)
        return page

    def _build_ai_api_fields(self, grid: QGridLayout) -> None:
        """API key + Model (OpenAI) — dùng chung cột 1/2 của grid với field Codex CLI."""
        self.openai_api_key_label = QLabel("API key")
        self.openai_api_key_edit = QLineEdit()
        self.openai_api_key_edit.setPlaceholderText("sk-...")
        self.openai_api_key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.openai_model_label = QLabel("Model")
        self.openai_model_combo = self._create_model_combo()

        grid.addWidget(self.openai_api_key_label, 0, 1)
        grid.addWidget(self.openai_api_key_edit, 1, 1)
        grid.addWidget(self.openai_model_label, 0, 2)
        grid.addWidget(self.openai_model_combo, 1, 2)

        self._api_engine_widgets = [
            self.openai_api_key_label,
            self.openai_api_key_edit,
            self.openai_model_label,
            self.openai_model_combo,
        ]

    def _build_ai_codex_fields(self, grid: QGridLayout) -> None:
        """Model + Reasoning (Codex CLI) — cùng ô grid với field OpenAI, ẩn/hiện theo Engine."""
        self.codex_model_label = QLabel("Model")
        self.codex_model_combo = QComboBox()
        for label, value in CODEX_MODEL_OPTIONS:
            self.codex_model_combo.addItem(label, value)
        self.codex_reasoning_label = QLabel("Mức suy luận")
        self.codex_reasoning_combo = QComboBox()
        for label, value in CODEX_REASONING_OPTIONS:
            self.codex_reasoning_combo.addItem(label, value)

        grid.addWidget(self.codex_model_label, 0, 1)
        grid.addWidget(self.codex_model_combo, 1, 1)
        grid.addWidget(self.codex_reasoning_label, 0, 2)
        grid.addWidget(self.codex_reasoning_combo, 1, 2)

        self._codex_engine_widgets = [
            self.codex_model_label,
            self.codex_model_combo,
            self.codex_reasoning_label,
            self.codex_reasoning_combo,
        ]

    def _build_ai_codex_status_row(self) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setSpacing(10)
        self.codex_login_status_label = QLabel("Chưa kiểm tra trạng thái.")
        self.codex_login_status_label.setStyleSheet(codex_auth_chip_style("neutral"))
        self.codex_login_status_label.setFixedHeight(26)
        self.codex_auth_btn = QPushButton("Đăng nhập")
        self.codex_auth_btn.setIconSize(QSize(15, 15))
        self.codex_auth_btn.clicked.connect(self._handle_codex_auth_button_clicked)
        row.addWidget(self.codex_login_status_label)
        row.addStretch(1)
        row.addWidget(self.codex_auth_btn)
        self._codex_engine_widgets.extend([self.codex_login_status_label, self.codex_auth_btn])
        return row

    def _build_download_page(self) -> QWidget:
        page, block_layout = self._create_page("Tải về")
        download_grid = QGridLayout()
        download_grid.setColumnStretch(0, 0)
        download_grid.setColumnStretch(1, 1)
        download_grid.setColumnStretch(2, 0)
        download_grid.setColumnStretch(3, 1)
        download_grid.setHorizontalSpacing(14)
        download_grid.setVerticalSpacing(12)

        self.auto_download_check = self._create_large_checkbox("Tự động download kết quả")
        download_grid.addWidget(self.auto_download_check, 0, 0, 1, 4)

        auto_hint = QLabel("Khi bật, app download từng stock ngay sau khi chọn xong cho từng row.")
        auto_hint.setWordWrap(True)
        auto_hint.setStyleSheet(MUTED_LABEL_STYLE)
        download_grid.addWidget(auto_hint, 1, 0, 1, 4)

        self.save_database_check = self._create_large_checkbox("Lưu asset vào database")
        download_grid.addWidget(self.save_database_check, 2, 0, 1, 4)

        database_hint = QLabel("Khi bật, app sẽ lưu asset đã tải vào SQLite và tự động reuse nếu gặp lại stock cũ. Khi tắt, app không check reuse DB và chỉ ghi provider/path vào CSV.")
        database_hint.setWordWrap(True)
        database_hint.setStyleSheet(MUTED_LABEL_STYLE)
        download_grid.addWidget(database_hint, 3, 0, 1, 4)

        self.video_size_limit_check = self._create_large_checkbox("Giới hạn dung lượng video")
        self.video_size_limit_check.toggled.connect(self._sync_video_size_limit_enabled)
        download_grid.addWidget(self.video_size_limit_check, 4, 0, 1, 4)

        self.video_max_size_spin = QSpinBox()
        self.video_max_size_spin.setRange(1, 2048)
        self.video_max_size_spin.setSuffix(" MB")
        self.video_max_size_spin.setMinimumWidth(130)
        download_grid.addWidget(QLabel("Dung lượng tối đa"), 5, 0)
        download_grid.addWidget(self.video_max_size_spin, 5, 1, alignment=Qt.AlignmentFlag.AlignLeft)

        hint = QLabel("Chỉ áp dụng cho stock-video. App kiểm tra dung lượng 1080P trên trang detail trước khi bấm download.")
        hint.setWordWrap(True)
        hint.setStyleSheet(MUTED_LABEL_STYLE)
        download_grid.addWidget(hint, 6, 0, 1, 4)

        block_layout.addLayout(download_grid)
        return page

    def _build_browser_page(self) -> QWidget:
        page, block_layout = self._create_page("Trình duyệt nhúng")
        hint = QLabel(
            "Xóa bộ nhớ đệm HTTP của các hồ sơ trình duyệt đã mở trong phiên này. "
            "Cookie và phiên đăng nhập được giữ lại."
        )
        hint.setWordWrap(True)
        hint.setStyleSheet(MUTED_LABEL_STYLE)
        block_layout.addWidget(hint)

        button = QPushButton("Xóa cache trình duyệt")
        button.clicked.connect(self.browser_cache_clear_requested.emit)
        block_layout.addWidget(button, alignment=Qt.AlignmentFlag.AlignLeft)

        self.browser_cache_status = QLabel()
        self.browser_cache_status.setWordWrap(True)
        self.browser_cache_status.setStyleSheet(MUTED_LABEL_STYLE)
        block_layout.addWidget(self.browser_cache_status)
        return page

    def _create_page(self, title_text: str) -> tuple[QWidget, QVBoxLayout]:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(0)

        block, block_layout = self._create_settings_block(title_text)
        layout.addWidget(block, alignment=Qt.AlignmentFlag.AlignTop)
        layout.addStretch(1)
        return page, block_layout

    def _create_settings_block(self, title_text: str) -> tuple[QGroupBox, QVBoxLayout]:
        block = QGroupBox(title_text)
        block.setObjectName("SettingsPageBlock")
        block_layout = QVBoxLayout(block)
        block_layout.setContentsMargins(12, 12, 12, 12)
        block_layout.setSpacing(10)
        return block, block_layout

    def _build_button_row(self) -> QHBoxLayout:
        reset_button = QPushButton("Hủy")
        reset_button.clicked.connect(self.reset_requested.emit)
        save_button = QPushButton("Lưu")
        save_button.setDefault(True)
        save_button.clicked.connect(self._request_save)

        button_row = QHBoxLayout()
        button_row.setContentsMargins(14, 10, 14, 10)
        button_row.addStretch(1)
        button_row.addWidget(reset_button)
        button_row.addWidget(save_button)
        return button_row

    def _select_page(self, index: int) -> None:
        self.pages.setCurrentIndex(index)
        for button_index, button in enumerate(self.nav_buttons):
            button.setChecked(button_index == index)

    def _create_model_combo(self) -> QComboBox:
        combo = QComboBox()
        combo.setItemDelegate(ModelOptionDelegate(combo))
        combo.view().setMinimumWidth(270)
        combo.view().setMaximumWidth(290)
        for model_id in OPENAI_MODEL_OPTIONS:
            combo.addItem(model_id, model_id)
            index = combo.count() - 1
            badge = OPENAI_MODEL_BADGES.get(model_id)
            if not badge:
                continue
            badge_text, badge_note = badge
            combo.setItemData(index, badge_text, MODEL_BADGE_ROLE)
            combo.setItemData(index, badge_note, MODEL_BADGE_NOTE_ROLE)
            combo.setItemData(index, f"{badge_text}: {badge_note}", Qt.ItemDataRole.ToolTipRole)
        return combo

    def _create_large_checkbox(self, text: str) -> QCheckBox:
        checkbox = LargeCheckBox(text)
        checkbox.setObjectName("LargeCheckBox")
        checkbox.setMinimumHeight(32)
        return checkbox

    def _create_section_label(self, text: str) -> QLabel:
        label = QLabel(text)
        label.setStyleSheet("color:#8b5cf6; font-weight:800;")
        return label

    def load_settings(self, settings: AppSettings) -> None:
        self.top_results_spin.setValue(settings.top_results_per_query)
        self.search_url_edit.setText(settings.search_url_template)
        self.photo_search_url_edit.setText(settings.photo_search_url_template)
        self.pexels_api_key_edit.setPlainText(settings.pexels_api_key)
        self.pixabay_api_key_edit.setText(settings.pixabay_api_key)
        self.dvids_api_key_edit.setText(settings.dvids_api_key)
        self.auto_download_check.setChecked(settings.auto_download_results)
        self.save_database_check.setChecked(settings.save_downloads_to_database)
        self.proxy_socks5_check.setChecked(settings.proxy_socks5_enabled)
        self.proxy_host_edit.setText(settings.proxy_host)
        self.proxy_port_spin.setValue(settings.proxy_port)
        self.proxy_username_edit.setText(settings.proxy_username)
        self.proxy_password_edit.setText(settings.proxy_password)
        self._sync_proxy_inputs_enabled(settings.proxy_socks5_enabled)
        self.ai_scoring_check.setChecked(settings.ai_scoring_enabled)
        self.ai_thumbnail_scoring_check.setChecked(settings.ai_thumbnail_scoring_enabled)
        self.openai_api_key_edit.setText(settings.openai_api_key)
        model_index = self.openai_model_combo.findData(settings.openai_model)
        self.openai_model_combo.setCurrentIndex(model_index if model_index >= 0 else 0)
        codex_model_index = self.codex_model_combo.findData(settings.codex_model)
        self.codex_model_combo.setCurrentIndex(codex_model_index if codex_model_index >= 0 else 0)
        codex_reasoning_index = self.codex_reasoning_combo.findData(settings.codex_reasoning_effort)
        self.codex_reasoning_combo.setCurrentIndex(codex_reasoning_index if codex_reasoning_index >= 0 else 0)
        # setCurrentIndex tự phát signal currentIndexChanged -> _sync_ai_engine_fields nếu index đổi
        # (combo luôn khởi tạo ở index 0); gọi thêm _sync_ai_engine_fields ở đây sẽ chạy trùng, khiến
        # lần check trạng thái Codex CLI đầu bị kill giữa chừng và làm nhiễu lần check hợp lệ sau đó.
        engine_index = self.ai_engine_combo.findData(settings.ai_engine)
        self.ai_engine_combo.setCurrentIndex(engine_index if engine_index >= 0 else 0)
        self.ai_retry_check.setChecked(settings.ai_retry_enabled)
        self.ai_retry_spin.setValue(settings.ai_retry_attempts)
        self._sync_ai_retry_enabled(settings.ai_retry_enabled)
        self.video_size_limit_check.setChecked(settings.video_size_limit_enabled)
        self.video_max_size_spin.setValue(settings.video_max_size_mb)
        self._sync_video_size_limit_enabled(settings.video_size_limit_enabled)

        closest_label = min(ZOOM_OPTIONS, key=lambda label: abs(ZOOM_OPTIONS[label] - settings.browser_zoom))
        self.zoom_combo.setCurrentText(closest_label)

    def _request_save(self) -> None:
        """Chỉ lưu khi URL template là trang search Envato hợp lệ."""
        if not is_valid_search_url_template(self.search_url_edit.text()):
            QMessageBox.warning(
                self,
                "URL template không hợp lệ",
                "Hãy paste URL từ trang search Envato, ví dụ https://app.envato.com/search?term=tiger&...",
            )
            return
        if not is_valid_search_url_template(self.photo_search_url_edit.text()):
            QMessageBox.warning(
                self,
                "URL photo template không hợp lệ",
                "Hãy paste URL từ trang search photo Envato, ví dụ https://app.envato.com/search?term=tiger&itemType=photos&...",
            )
            return
        engine = self.ai_engine_combo.currentData()
        if self.ai_scoring_check.isChecked() and engine == AI_ENGINE_API and not self.openai_api_key_edit.text().strip():
            QMessageBox.warning(
                self,
                "Thiếu OpenAI API key",
                "Hãy nhập OpenAI API key hoặc tắt AI scoring.",
            )
            return
        if self.ai_scoring_check.isChecked() and engine == AI_ENGINE_CODEX_CLI and not resolve_codex_cli_path():
            QMessageBox.warning(
                self,
                "Không tìm thấy Codex CLI",
                "Không tìm thấy lệnh `codex` trong PATH. Hãy cài đặt Codex CLI và đăng nhập trước, "
                "hoặc chọn AI Engine khác.",
            )
            return
        if self.proxy_socks5_check.isChecked() and (
            not self.proxy_host_edit.text().strip() or self.proxy_port_spin.value() <= 0
        ):
            QMessageBox.warning(
                self,
                "Thiếu thông tin proxy",
                "Hãy nhập Host và Port hợp lệ, hoặc tắt Chạy qua proxy (SOCKS5).",
            )
            return
        self.save_requested.emit()

    def _sync_ai_retry_enabled(self, checked: bool) -> None:
        """Bật/tắt ô nhập số lần retry theo checkbox."""
        self.ai_retry_spin.setEnabled(checked)

    def _sync_ai_engine_fields(self, index: int) -> None:
        """Ẩn/hiện field theo AI Engine đang chọn (không bọc widget riêng để tránh lệch màu nền/dư khoảng trống)."""
        is_codex = self.ai_engine_combo.itemData(index) == AI_ENGINE_CODEX_CLI
        for widget in self._api_engine_widgets:
            widget.setVisible(not is_codex)
        self.ai_thumbnail_scoring_check.setVisible(not is_codex)
        self.ai_thumbnail_scoring_hint.setVisible(not is_codex)
        for widget in self._codex_engine_widgets:
            widget.setVisible(is_codex)
        if is_codex:
            self._refresh_codex_login_status()

    def _apply_codex_auth_state(self, state: str, detail: str = "") -> None:
        """Cập nhật đồng bộ chip trạng thái + label/icon/enable của nút Login/Logout theo 1 state."""
        self._codex_auth_state = state
        if state == "checking":
            self._set_codex_chip("● Đang kiểm tra ChatGPT...", "neutral")
            self._set_codex_button("Đang kiểm tra", None, False)
        elif state == "login_running":
            self._set_codex_chip("● Đang mở trình duyệt đăng nhập...", "neutral")
            self._set_codex_button("Đang đăng nhập", self._codex_login_icon, False)
        elif state == "logout_running":
            self._set_codex_chip("● Đang đăng xuất...", "neutral")
            self._set_codex_button("Đang đăng xuất", self._codex_logout_icon, False)
        elif state == "logged_in":
            self._set_codex_chip("● Đã đăng nhập ChatGPT", "success")
            self._set_codex_button("Đăng xuất", self._codex_logout_icon, True)
        elif state == "runtime_missing":
            self._set_codex_chip("✕ Không tìm thấy Codex CLI", "error")
            self._set_codex_button("Kiểm tra lại", None, True)
        elif state == "error":
            self._set_codex_chip(f"✕ {detail or 'Lỗi kiểm tra Codex CLI'}", "error")
            self._set_codex_button("Kiểm tra lại", None, True)
        else:
            self._set_codex_chip("✕ Chưa đăng nhập ChatGPT", "error")
            self._set_codex_button("Đăng nhập", self._codex_login_icon, True)

    def _set_codex_chip(self, text: str, kind: str) -> None:
        self.codex_login_status_label.setText(text)
        self.codex_login_status_label.setStyleSheet(codex_auth_chip_style(kind))

    def _set_codex_button(self, text: str, icon: QIcon | None, enabled: bool) -> None:
        self.codex_auth_btn.setText(text)
        self.codex_auth_btn.setIcon(icon or QIcon())
        self.codex_auth_btn.setEnabled(enabled)

    def _handle_codex_auth_button_clicked(self) -> None:
        """1 nút duy nhất: Logout khi đang login, Login khi đang logout/lỗi, check lại khi thiếu CLI."""
        if self._codex_auth_state == "logged_in":
            self._confirm_and_run_codex_logout()
        elif self._codex_auth_state in {"not_logged_in", "error", "unknown"}:
            self._codex_auth.start_login()
        elif self._codex_auth_state == "runtime_missing":
            self._refresh_codex_login_status()

    def _refresh_codex_login_status(self) -> None:
        self._codex_auth.refresh_login_status()

    def _confirm_and_run_codex_logout(self) -> None:
        """Xác nhận trước khi đăng xuất, vì phiên Codex CLI dùng chung cho toàn máy."""
        confirmed = QMessageBox.question(
            self,
            "Đăng xuất Codex CLI",
            "Đăng xuất sẽ gỡ phiên đăng nhập Codex CLI dùng chung cho TOÀN BỘ project/tool khác đang "
            "dùng Codex CLI trên máy này, không chỉ riêng Youtube Suite AI.\n\n"
            "Bạn có chắc muốn đăng xuất?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if confirmed != QMessageBox.StandardButton.Yes:
            return
        self._codex_auth.start_logout()

    def _sync_video_size_limit_enabled(self, checked: bool) -> None:
        """Bật/tắt ô nhập giới hạn dung lượng video."""
        self.video_max_size_spin.setEnabled(checked)

    def _sync_proxy_inputs_enabled(self, checked: bool) -> None:
        """Bật/tắt các ô nhập SOCKS5 theo checkbox proxy."""
        for widget in (
            self.proxy_host_edit,
            self.proxy_port_spin,
            self.proxy_username_edit,
            self.proxy_password_edit,
        ):
            widget.setEnabled(checked)
        if hasattr(self, "check_proxy_btn"):
            self.check_proxy_btn.setEnabled(checked)
        if hasattr(self, "proxy_status_label") and not checked:
            self._set_proxy_status("Proxy đang tắt.", "muted")

    def _maybe_split_proxy_bundle(self, text: str) -> None:
        """Tự tách proxy dạng host:port:username:password khi paste vào ô Host."""
        if self._syncing_proxy_bundle:
            return

        raw = text.strip()
        parts = raw.split(":", 3)
        if len(parts) != 4:
            return

        host, port_text, username, password = [part.strip() for part in parts]
        if not host or not port_text.isdigit():
            return

        port = int(port_text)
        if port <= 0 or port > 65535:
            return

        self._syncing_proxy_bundle = True
        try:
            self.proxy_host_edit.setText(host)
            self.proxy_port_spin.setValue(port)
            self.proxy_username_edit.setText(username)
            self.proxy_password_edit.setText(password)
        finally:
            self._syncing_proxy_bundle = False

    def _check_proxy_status(self) -> None:
        """Kiểm tra proxy bằng request lấy public IP qua SOCKS5."""
        host = self.proxy_host_edit.text().strip()
        port = self.proxy_port_spin.value()
        if not self.proxy_socks5_check.isChecked():
            self._set_proxy_status("Proxy đang tắt.", "muted")
            return
        if not host or port <= 0:
            self._set_proxy_status("Thiếu Host hoặc Port.", "error")
            return

        self._cancel_proxy_check()
        self._proxy_check_timed_out = False
        self.check_proxy_btn.setEnabled(False)
        self.check_proxy_btn.setText("Đang kiểm tra...")
        self._set_proxy_status("Đang kiểm tra proxy...", "muted")

        proxy = QNetworkProxy()
        proxy.setType(QNetworkProxy.ProxyType.Socks5Proxy)
        proxy.setHostName(host)
        proxy.setPort(port)
        username = self.proxy_username_edit.text().strip()
        password = self.proxy_password_edit.text().strip()
        if username:
            proxy.setUser(username)
        if password:
            proxy.setPassword(password)

        self._proxy_check_manager = QNetworkAccessManager(self)
        self._proxy_check_manager.setProxy(proxy)
        request = QNetworkRequest(QUrl("https://api.ipify.org?format=json"))
        request.setRawHeader(b"User-Agent", b"FootageFinderAI/0.1")
        self._proxy_check_reply = self._proxy_check_manager.get(request)
        self._proxy_check_reply.finished.connect(self._handle_proxy_check_finished)

        self._proxy_check_timer = QTimer(self)
        self._proxy_check_timer.setSingleShot(True)
        self._proxy_check_timer.timeout.connect(self._handle_proxy_check_timeout)
        self._proxy_check_timer.start(10000)

    def _handle_proxy_check_finished(self) -> None:
        """Nhận kết quả kiểm tra proxy."""
        reply = self._proxy_check_reply
        if reply is None:
            return

        if self._proxy_check_timer is not None:
            self._proxy_check_timer.stop()
            self._proxy_check_timer.deleteLater()
            self._proxy_check_timer = None

        if self._proxy_check_timed_out:
            pass
        elif reply.error() != QNetworkReply.NetworkError.NoError:
            self._set_proxy_status(f"Proxy lỗi: {reply.errorString()}", "error")
        else:
            raw = bytes(reply.readAll()).decode("utf-8", errors="replace")
            try:
                payload = json.loads(raw)
            except json.JSONDecodeError:
                payload = {}
            ip = str(payload.get("ip") or raw).strip()
            self._set_proxy_status(f"Proxy OK - IP: {ip}", "success")

        reply.deleteLater()
        self._proxy_check_reply = None
        if self._proxy_check_manager is not None:
            self._proxy_check_manager.deleteLater()
            self._proxy_check_manager = None
        self.check_proxy_btn.setText("Kiểm tra proxy")
        self.check_proxy_btn.setEnabled(self.proxy_socks5_check.isChecked())
        self._proxy_check_timed_out = False

    def _handle_proxy_check_timeout(self) -> None:
        """Dừng check proxy nếu quá thời gian chờ."""
        if self._proxy_check_reply is not None:
            self._proxy_check_timed_out = True
            self._proxy_check_reply.abort()
        self._set_proxy_status("Proxy timeout sau 10 giây.", "error")

    def _cancel_proxy_check(self) -> None:
        """Hủy request check proxy đang chạy nếu user bấm lại."""
        if self._proxy_check_timer is not None:
            self._proxy_check_timer.stop()
            self._proxy_check_timer.deleteLater()
            self._proxy_check_timer = None
        if self._proxy_check_reply is not None:
            self._proxy_check_reply.abort()
            self._proxy_check_reply.deleteLater()
            self._proxy_check_reply = None
        if self._proxy_check_manager is not None:
            self._proxy_check_manager.deleteLater()
            self._proxy_check_manager = None
        self._proxy_check_timed_out = False

    def _set_proxy_status(self, message: str, status: str) -> None:
        """Hiển thị trạng thái check proxy."""
        colors = {
            "success": "#4ade80",
            "error": "#f87171",
            "muted": "#9aa7bd",
        }
        self.proxy_status_label.setText(message)
        self.proxy_status_label.setStyleSheet(f"background: transparent; color:{colors.get(status, colors['muted'])};")
