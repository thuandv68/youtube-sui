"""Cột phiên Envato ở tab Đăng nhập Envato (bên trái trình duyệt): một tài khoản, đăng nhập bằng file cookie .txt.

Ba khối từ trên xuống: trạng thái đăng nhập · file cookie (chọn / nạp lại) · thông tin lần nạp.
"""

from __future__ import annotations

import time
from pathlib import Path

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from app.paths import portable_root, user_data_dir
from features.footage.application.envato_session import EnvatoSessionManager
from features.generation.ui.video_page import _icon
from providers.stock.envato.session_store import COOKIE_DOMAIN, SESSION_COOKIES
from ui.widgets.cookie_dialog import ask_account_cookies

_TEXT = "#d6deee"
_MUTED = "#6f7c91"
_COOKIE_WARN_SECONDS = 7 * 24 * 3600
# Nút dán cookie tay (dùng lúc dò lỗi đăng nhập): tạm ẩn, chỉ nạp bằng file.
SHOW_PASTE_BUTTON = False

# state (chuỗi LOGIN_* của cửa sổ chính) → (chữ, màu chấm, màu nền pill)
_STATES = {
    "logged_in": ("Đã đăng nhập", "#4ade80", "#12301f"),
    "not_logged_in": ("Chưa đăng nhập", "#f87171", "#3a1818"),
    "checking": ("Đang kiểm tra…", "#facc15", "#3a3212"),
    "not_checked": ("Chưa kiểm tra", "#9aa7bd", "#1d2a3d"),
}


def _default_cookie_dir() -> Path:
    """Thư mục `.secrets` gần nhất phía trên tool (ngoài repo, gom các key về một chỗ); không có thì `data\\`."""
    for parent in portable_root().parents:
        candidate = parent / ".secrets"
        if candidate.is_dir():
            return candidate
    return user_data_dir()


def _fmt(ts: float, pattern: str = "%H:%M %d/%m/%Y") -> str:
    return time.strftime(pattern, time.localtime(ts)) if ts else "—"


class EnvatoSessionPanel(QWidget):
    """Chỉ hiển thị và gửi lệnh cho EnvatoSessionManager; kiểm tra đăng nhập do cửa sổ chính làm."""

    check_requested = Signal()

    def __init__(self, manager: EnvatoSessionManager, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.manager = manager
        self._build()
        manager.changed.connect(self.refresh)
        manager.export_finished.connect(self._on_export_finished)
        self.refresh()
        self.set_login_state("not_checked")

    # ---------- dựng giao diện ----------

    def _build(self) -> None:
        self.setMinimumWidth(300)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setObjectName("EnvatoSessionPanel")
        self.setStyleSheet(
            "QWidget#EnvatoSessionPanel { background:#0f1726; border:1px solid #27364d; border-radius:10px; }"
            "QLabel { background:transparent; }"
            "QFrame#Divider { background:#27364d; border:0; max-height:1px; min-height:1px; }"
        )
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 10, 10, 14)
        layout.setSpacing(10)

        # Tiêu đề + nút kiểm tra lại
        head = QHBoxLayout()
        head.setSpacing(2)
        title = QLabel("Phiên Envato")
        title.setStyleSheet("color:#f7f9ff; font-size:14px; font-weight:700;")
        head.addWidget(title, 1)
        self.check_btn = QToolButton()
        self.check_btn.setIcon(_icon("refresh.svg"))
        self.check_btn.setIconSize(QSize(16, 16))
        self.check_btn.setAutoRaise(True)
        self.check_btn.setToolTip("Kiểm tra đăng nhập")
        self.check_btn.setStyleSheet(
            "QToolButton { background:transparent; border:0; border-radius:6px; padding:5px; }"
            "QToolButton:hover { background:#1d2a3d; }"
        )
        self.check_btn.clicked.connect(self.check_requested)
        head.addWidget(self.check_btn)
        layout.addLayout(head)

        # Trạng thái đăng nhập: pill màu
        self.state_label = QLabel("")
        self.state_label.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        layout.addWidget(self.state_label, 0, Qt.AlignmentFlag.AlignLeft)

        layout.addWidget(self._divider())

        # File cookie
        layout.addWidget(self._section("FILE COOKIE"))
        self.file_name_label = QLabel("")
        self.file_name_label.setStyleSheet(f"color:{_TEXT}; font-weight:600;")
        layout.addWidget(self.file_name_label)
        self.file_dir_label = QLabel("")
        self.file_dir_label.setStyleSheet(f"color:{_MUTED}; font-size:11px;")
        layout.addWidget(self.file_dir_label)
        self.file_warn_label = QLabel("")
        self.file_warn_label.setWordWrap(True)
        self.file_warn_label.setStyleSheet("color:#facc15; font-size:11px;")
        layout.addWidget(self.file_warn_label)

        buttons = QHBoxLayout()
        buttons.setSpacing(6)
        self.choose_btn = QPushButton("Chọn file…")
        self.choose_btn.setObjectName("PrimaryButton")
        self.choose_btn.setIcon(_icon("folder-open.svg"))
        self.choose_btn.clicked.connect(self._choose_file)
        buttons.addWidget(self.choose_btn, 1)
        self.reload_btn = QPushButton("Nạp lại")
        self.reload_btn.setIcon(_icon("refresh.svg"))
        self.reload_btn.setToolTip("Đọc lại file cookie (sau khi bạn cập nhật file)")
        self.reload_btn.clicked.connect(self.manager.reload)
        buttons.addWidget(self.reload_btn, 1)
        layout.addLayout(buttons)
        self.export_btn = QPushButton("Export cookie…")
        self.export_btn.setToolTip("Lưu phiên Envato hiện tại để nạp trên máy khác")
        self.export_btn.clicked.connect(self._export_cookies)
        layout.addWidget(self.export_btn)
        self.paste_btn = QPushButton("Dán cookie…")
        self.paste_btn.setIcon(_icon("notes.svg"))
        self.paste_btn.setToolTip("Dán JSON Cookie-Editor / cookies.txt / chuỗi name=value (bỏ liên kết file)")
        self.paste_btn.clicked.connect(self._paste_cookies)
        self.paste_btn.setVisible(SHOW_PASTE_BUTTON)
        layout.addWidget(self.paste_btn)

        self.auto_box = QCheckBox("Tự nạp lại khi file thay đổi")
        self.auto_box.setStyleSheet("QCheckBox { background:transparent; color:#aab5c5; font-size:11px; }")
        self.auto_box.setToolTip("Theo dõi file cookie: sửa/ghi đè file thì tool tự nạp lại và kiểm tra đăng nhập (cả lúc mở app).")
        self.auto_box.setChecked(self.manager.session.auto_reload)
        self.auto_box.toggled.connect(self.manager.set_auto_reload)
        layout.addWidget(self.auto_box)

        layout.addWidget(self._divider())

        # Thông tin lần nạp
        layout.addWidget(self._section("LẦN NẠP GẦN NHẤT"))
        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(6)
        grid.setColumnStretch(1, 1)
        self.info_values: dict[str, QLabel] = {}
        for row, (key, label) in enumerate((
            ("count", "Số cookie"),
            ("imported", "Nạp lúc"),
            ("modified", "File sửa lúc"),
            ("expires", "Hạn đăng nhập"),
        )):
            name = QLabel(label)
            name.setStyleSheet(f"color:{_MUTED};")
            value = QLabel("—")
            value.setStyleSheet(f"color:{_TEXT};")
            value.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            grid.addWidget(name, row, 0)
            grid.addWidget(value, row, 1)
            self.info_values[key] = value
        layout.addLayout(grid)

        layout.addStretch(1)

        hint = QLabel(
            "Nút Export cookie lưu cả phiên app.envato.com và account.envato.com. "
            "File này cho phép đăng nhập như tài khoản của bạn, hãy chuyển bằng kênh an toàn và xóa sau khi nạp. "
            "App vẫn hỗ trợ cookies.txt, JSON Cookie-Editor hoặc chuỗi name=value. "
            "Để file ngoài repo git (vd. thư mục .secrets), không để ở thư mục đồng bộ cloud."
        )
        hint.setWordWrap(True)
        hint.setStyleSheet(f"color:{_MUTED}; font-size:11px;")
        layout.addWidget(hint)

    @staticmethod
    def _divider() -> QFrame:
        line = QFrame()
        line.setObjectName("Divider")
        return line

    @staticmethod
    def _section(text: str) -> QLabel:
        label = QLabel(text)
        label.setStyleSheet(f"color:{_MUTED}; font-size:10px; font-weight:700; letter-spacing:1px;")
        return label

    # ---------- hiển thị ----------

    def set_login_state(self, state: str) -> None:
        text, dot, bg = _STATES.get(state, _STATES["not_checked"])
        self.state_label.setText(f"<span style='color:{dot};'>●</span>&nbsp; {text}")
        self.state_label.setStyleSheet(
            f"background:{bg}; color:{_TEXT}; border-radius:11px; padding:3px 12px; font-weight:600;"
        )
        self.check_btn.setEnabled(state != "checking")

    def refresh(self) -> None:
        session = self.manager.session
        path = session.file_path()
        if path is None:
            pasted = bool(session.imported_at)
            self.file_name_label.setText("Đang dùng cookie dán tay" if pasted else "Chưa chọn file cookie")
            self.file_name_label.setStyleSheet(f"color:{_TEXT if pasted else _MUTED}; font-style:italic;")
            self.file_dir_label.setText("Đăng nhập tay trong trình duyệt bên phải vẫn được.")
            self.file_name_label.setToolTip("")
        else:
            self.file_name_label.setText(path.name)
            self.file_name_label.setStyleSheet(f"color:{_TEXT}; font-weight:600;")
            self.file_name_label.setToolTip(str(path))
            metrics = self.file_dir_label.fontMetrics()
            width = max(120, self.width() - 40)
            self.file_dir_label.setText(metrics.elidedText(str(path.parent), Qt.TextElideMode.ElideMiddle, width))
            self.file_dir_label.setToolTip(str(path.parent))

        warn = ""
        now = time.time()
        if path is not None and not path.is_file():
            warn = "Không thấy file ở đường dẫn này (đã đổi tên/xóa?)."
        elif session.imported_at and not session.has_sso:
            warn = (
                "Thiếu cookie envatosession (account.envato.com) nên sẽ bị out khi tải lại. "
                "Export thêm ở tab account.envato.com rồi ghép vào cùng file."
            )
        elif session.file_changed():
            warn = "File đã sửa sau lần nạp gần nhất: bấm Nạp lại."
        elif session.cookie_expires and session.cookie_expires < now:
            warn = "Cookie đăng nhập đã hết hạn: lấy cookie mới, ghi đè file rồi Nạp lại."
        elif session.cookie_expires and session.cookie_expires - now < _COOKIE_WARN_SECONDS:
            warn = "Cookie đăng nhập sắp hết hạn, nên cập nhật file."
        self.file_warn_label.setText(warn)
        self.file_warn_label.setVisible(bool(warn))
        self.reload_btn.setEnabled(path is not None)
        self.choose_btn.setText("Đổi file…" if path is not None else "Chọn file…")

        self.info_values["count"].setText(str(session.cookie_count) if session.imported_at else "—")
        self.info_values["imported"].setText(_fmt(session.imported_at))
        self.info_values["modified"].setText(_fmt(path.stat().st_mtime) if path is not None and path.is_file() else "—")
        self.info_values["expires"].setText(_fmt(session.cookie_expires, "%d/%m/%Y") if session.cookie_expires else "không rõ" if session.imported_at else "—")

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self.refresh()

    # ---------- lệnh ----------

    def _choose_file(self) -> None:
        current = self.manager.session.file_path()
        start = str(current.parent if current is not None and current.parent.is_dir() else _default_cookie_dir())
        path, _ = QFileDialog.getOpenFileName(self, "Chọn file cookie Envato", start, "File cookie (*.json *.txt);;Tất cả (*.*)")
        if path:
            self.manager.load_file(path)

    def _export_cookies(self) -> None:
        answer = QMessageBox.warning(
            self,
            "Export cookie Envato",
            "File export có thể dùng để truy cập tài khoản Envato của bạn. "
            "Chỉ lưu ở nơi an toàn, không gửi qua kênh công khai và xóa sau khi chuyển máy.\n\nTiếp tục export?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        start = _default_cookie_dir() / f"envato_cookies_{time.strftime('%Y%m%d_%H%M%S')}.json"
        path, _ = QFileDialog.getSaveFileName(
            self, "Lưu cookie Envato", str(start), "Cookie Envato (*.json);;Tất cả (*.*)",
        )
        if not path:
            return
        if not Path(path).suffix:
            path += ".json"
        if self.manager.export_file(path):
            self.export_btn.setEnabled(False)
            self.export_btn.setText("Đang export…")

    def _on_export_finished(self, ok: bool, message: str) -> None:
        self.export_btn.setEnabled(True)
        self.export_btn.setText("Export cookie…")
        if ok:
            QMessageBox.information(self, "Export cookie Envato", message)
        else:
            QMessageBox.warning(self, "Export cookie Envato", message)

    def _paste_cookies(self) -> None:
        answer = ask_account_cookies(
            self, "Dán cookie Envato", domain=COOKIE_DOMAIN, session_cookie=SESSION_COOKIES, require_session=False,
        )
        if answer is not None:
            self.manager.load_specs(answer[1])
