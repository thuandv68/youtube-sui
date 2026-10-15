"""Hộp thoại dán cookie để thêm/cập nhật tài khoản đăng nhập trong browser nhúng."""

from __future__ import annotations

import time

from PySide6.QtWidgets import QDialog, QDialogButtonBox, QLabel, QLineEdit, QPlainTextEdit, QVBoxLayout, QWidget

from infrastructure.browser.cookie_import import CookieImportError, CookieSpec, cookie_expiry, parse_cookies

_OK_STYLE = "color:#4ade80;"
_ERROR_STYLE = "color:#f87171;"
_WARN_STYLE = "color:#facc15;"


def ask_account_cookies(
    parent: QWidget,
    title: str,
    *,
    domain: str,
    session_cookie: str | tuple[str, ...],
    name: str | None = None,
    require_session: bool = True,
) -> tuple[str, list[CookieSpec]] | None:
    """Trả về (tên, cookie) hoặc None nếu hủy. `name=None` thì không hỏi tên (cập nhật cookie).

    `session_cookie`: tên cookie phiên (một trong các tên nếu là tuple). `require_session=False`: thiếu cookie
    phiên chỉ cảnh báo (tên cookie phiên của trang chưa chắc chắn), vẫn cho lưu.
    """
    names = (session_cookie,) if isinstance(session_cookie, str) else tuple(session_cookie)
    label = " / ".join(names)
    dialog = QDialog(parent)
    dialog.setWindowTitle(title)
    dialog.resize(640, 440)
    layout = QVBoxLayout(dialog)

    name_edit: QLineEdit | None = None
    if name is not None:
        layout.addWidget(QLabel("Tên gợi nhớ"))
        name_edit = QLineEdit(name)
        layout.addWidget(name_edit)

    hint = QLabel("Cookie: JSON export từ extension (Cookie-Editor, EditThisCookie) hoặc chuỗi name=value; name2=value2.")
    hint.setWordWrap(True)
    layout.addWidget(hint)
    editor = QPlainTextEdit()
    editor.setPlaceholderText(f'[{{"domain": "{domain}", "name": "{names[0]}", "value": "..."}}]')
    layout.addWidget(editor, 1)
    status = QLabel("")
    status.setWordWrap(True)
    layout.addWidget(status)
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
    buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Lưu và kiểm tra")
    buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("Hủy")
    layout.addWidget(buttons)

    parsed: dict[str, list[CookieSpec]] = {"specs": []}

    def validate() -> bool:
        parsed["specs"] = []
        text = editor.toPlainText()
        if not text.strip():
            status.setText("")
            return False
        try:
            specs = parse_cookies(text, domain)
        except CookieImportError as exc:
            status.setStyleSheet(_ERROR_STYLE)
            status.setText(str(exc))
            return False
        found = next((n for n in names if any(spec.name == n for spec in specs)), "")
        if not found:
            missing = f"Đọc được {len(specs)} cookie nhưng thiếu {label} (cookie phiên đăng nhập)"
            if require_session:
                status.setStyleSheet(_ERROR_STYLE)
                status.setText(missing + ".")
                return False
            status.setStyleSheet(_WARN_STYLE)
            status.setText(missing + ": vẫn lưu được, tool kiểm tra đăng nhập ngay sau khi lưu.")
            parsed["specs"] = specs
            return True
        expires = cookie_expiry(specs, found)
        until = f", hạn đến {time.strftime('%d/%m/%Y', time.localtime(expires))}" if expires else ""
        if expires and expires < time.time():
            status.setStyleSheet(_ERROR_STYLE)
            status.setText(f"{found} đã hết hạn{until}. Lấy cookie mới.")
            return False
        status.setStyleSheet(_OK_STYLE)
        status.setText(f"Đọc được {len(specs)} cookie, có {found}{until}.")
        parsed["specs"] = specs
        return True

    def accept() -> None:
        if not validate():
            if not status.text():
                status.setStyleSheet(_ERROR_STYLE)
                status.setText("Dán cookie trước.")
            return
        dialog.accept()

    editor.textChanged.connect(validate)
    buttons.accepted.connect(accept)
    buttons.rejected.connect(dialog.reject)
    if dialog.exec() != QDialog.DialogCode.Accepted:
        return None
    return (name_edit.text().strip() if name_edit is not None else ""), parsed["specs"]
