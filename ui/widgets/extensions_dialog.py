"""Hộp thoại cài/bật/tắt/gỡ Chrome extension cho browser Google Flow."""

from __future__ import annotations

from PySide6.QtCore import Qt, QUrl
from PySide6.QtWebEngineCore import QWebEnginePage
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from infrastructure.browser.extensions import ExtensionEntry, ExtensionService

DIALOG_STYLE = """
    QDialog { background:#0c1422; }
    QLabel { background:transparent; color:#b8c4d8; }
    QLabel#ExtTitle { color:#f7f9ff; font-size:16px; font-weight:900; }
    QLabel#ExtName { color:#f7f9ff; font-weight:800; }
    QLabel#ExtError { color:#f87171; }
    QLabel#ExtStatus { color:#9aa7bd; }
    QFrame#ExtCard { background:#0f1726; border:1px solid #203049; border-radius:8px; }
    QScrollArea { border:0; background:transparent; }
    QCheckBox { color:#f7f9ff; background:transparent; }
"""


class ExtensionsDialog(QDialog):
    """Danh sách extension của profile Flow cùng các nút cài từ thư mục/file/Chrome Web Store."""

    def __init__(self, service: ExtensionService, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.service = service
        self.setWindowTitle("Chrome Extensions - Google Flow")
        self.resize(640, 520)
        self.setStyleSheet(DIALOG_STYLE)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(10)

        title = QLabel("Extensions")
        title.setObjectName("ExtTitle")
        layout.addWidget(title)
        hint = QLabel(
            "Extension chạy trong browser Google Flow (cùng profile với tool tạo video). "
            "Chỉ hỗ trợ extension Manifest V3; một số API của Chrome có thể chưa được QtWebEngine hỗ trợ."
        )
        hint.setWordWrap(True)
        layout.addWidget(hint)

        webstore_row = QHBoxLayout()
        self.webstore_edit = QLineEdit()
        self.webstore_edit.setPlaceholderText("Link Chrome Web Store hoặc ID extension (32 ký tự)")
        self.webstore_edit.returnPressed.connect(self._install_from_webstore)
        webstore_row.addWidget(self.webstore_edit, 1)
        webstore_btn = QPushButton("Cài từ Web Store")
        webstore_btn.clicked.connect(self._install_from_webstore)
        webstore_row.addWidget(webstore_btn)
        layout.addLayout(webstore_row)

        local_row = QHBoxLayout()
        folder_btn = QPushButton("Cài từ thư mục…")
        folder_btn.clicked.connect(self._install_from_folder)
        local_row.addWidget(folder_btn)
        file_btn = QPushButton("Cài từ file .zip/.crx…")
        file_btn.clicked.connect(self._install_from_file)
        local_row.addWidget(file_btn)
        local_row.addStretch(1)
        layout.addLayout(local_row)

        self.status_label = QLabel("")
        self.status_label.setObjectName("ExtStatus")
        self.status_label.setWordWrap(True)
        layout.addWidget(self.status_label)

        self.list_host = QWidget()
        self.list_layout = QVBoxLayout(self.list_host)
        self.list_layout.setContentsMargins(0, 0, 0, 0)
        self.list_layout.setSpacing(8)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(self.list_host)
        layout.addWidget(scroll, 1)

        close_row = QHBoxLayout()
        close_row.addStretch(1)
        close_btn = QPushButton("Đóng")
        close_btn.clicked.connect(self.accept)
        close_row.addWidget(close_btn)
        layout.addLayout(close_row)

        self.service.changed.connect(self._refresh)
        self.service.message.connect(self._show_status)
        self._refresh()

    def _refresh(self) -> None:
        while self.list_layout.count():
            item = self.list_layout.takeAt(0)
            if item.widget() is not None:
                item.widget().deleteLater()
        entries = self.service.extensions()
        if not entries:
            empty = QLabel("Chưa cài extension nào.")
            empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.list_layout.addWidget(empty)
        for entry in entries:
            self.list_layout.addWidget(self._build_card(entry))
        self.list_layout.addStretch(1)

    def _build_card(self, entry: ExtensionEntry) -> QWidget:
        card = QFrame()
        card.setObjectName("ExtCard")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(4)

        top = QHBoxLayout()
        name = QLabel(entry.name)
        name.setObjectName("ExtName")
        top.addWidget(name, 1)
        enabled_box = QCheckBox("Bật")
        enabled_box.setChecked(entry.enabled)
        enabled_box.toggled.connect(lambda checked, ext_id=entry.id: self.service.set_enabled(ext_id, checked))
        top.addWidget(enabled_box)
        if entry.popup_url and entry.enabled:
            popup_btn = QPushButton("Mở")
            popup_btn.setToolTip("Mở popup của extension (giống bấm icon trên thanh công cụ Chrome)")
            popup_btn.clicked.connect(lambda _=False, e=entry: self._open_popup(e))
            top.addWidget(popup_btn)
        remove_btn = QPushButton("Gỡ")
        remove_btn.clicked.connect(lambda _=False, e=entry: self._confirm_uninstall(e))
        top.addWidget(remove_btn)
        layout.addLayout(top)

        if entry.description:
            description = QLabel(entry.description)
            description.setWordWrap(True)
            layout.addWidget(description)
        extension_id = QLabel(f"ID: {entry.id}")
        extension_id.setObjectName("ExtStatus")
        extension_id.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(extension_id)
        if entry.error:
            error = QLabel(entry.error)
            error.setObjectName("ExtError")
            error.setWordWrap(True)
            layout.addWidget(error)
        return card

    def _show_status(self, level: str, text: str) -> None:
        color = {"ERROR": "#f87171", "WARN": "#fbbf24", "SUCCESS": "#4ade80"}.get(level, "#9aa7bd")
        self.status_label.setStyleSheet(f"color:{color};")
        self.status_label.setText(text)

    def _install_from_webstore(self) -> None:
        if self.service.install_from_webstore(self.webstore_edit.text()):
            self.webstore_edit.clear()

    def _install_from_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Chọn thư mục extension (có manifest.json)")
        if folder:
            self.service.install_from_path(folder)

    def _install_from_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Chọn file extension", "", "Chrome extension (*.zip *.crx)")
        if path:
            self.service.install_from_path(path)

    def _confirm_uninstall(self, entry: ExtensionEntry) -> None:
        answer = QMessageBox.question(self, "Gỡ extension", f"Gỡ extension \"{entry.name}\" khỏi browser Google Flow?")
        if answer == QMessageBox.StandardButton.Yes:
            self.service.uninstall(entry.id)

    def _open_popup(self, entry: ExtensionEntry) -> None:
        """Hiển thị trang popup của extension trong cửa sổ riêng dùng chung profile Flow."""
        popup = QDialog(self)
        popup.setWindowTitle(entry.name)
        popup.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        popup.resize(420, 600)
        popup_layout = QVBoxLayout(popup)
        popup_layout.setContentsMargins(0, 0, 0, 0)
        view = QWebEngineView(popup)
        view.setPage(QWebEnginePage(self.service.profile, view))
        view.load(QUrl(entry.popup_url))
        popup_layout.addWidget(view)
        popup.show()

