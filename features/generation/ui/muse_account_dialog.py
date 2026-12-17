"""Hộp thoại thêm/cập nhật tài khoản Muse: dán thẳng dòng thông tin tài khoản (`tên | email | link OTP | hatch_sess=...`,
nhiều dòng = nhiều tài khoản) hoặc cookie như cũ (JSON Cookie-Editor / chuỗi name=value)."""

from __future__ import annotations

import time

from PySide6.QtWidgets import QDialog, QDialogButtonBox, QLabel, QLineEdit, QPlainTextEdit, QVBoxLayout, QWidget

from infrastructure.browser.cookie_import import CookieImportError, cookie_expiry, parse_cookies
from providers.muse.account_line import (
    MUSE_COOKIE_DOMAIN,
    MuseAccountLine,
    looks_like_account_lines,
    parse_account_lines,
)

_OK_STYLE = "color:#4ade80;"
_ERROR_STYLE = "color:#f87171;"


def ask_muse_accounts(
    parent: QWidget,
    title: str,
    *,
    session_cookie: str,
    name: str | None = None,
    single: bool = False,
) -> list[MuseAccountLine] | None:
    """Trả về các tài khoản đọc được, None nếu hủy. `single=True` (cập nhật cookie): đúng một tài khoản.

    `name`: tên mặc định khi dán cookie trơn (không có dòng `|`); None = không hỏi tên.
    """
    dialog = QDialog(parent)
    dialog.setWindowTitle(title)
    dialog.resize(680, 460)
    layout = QVBoxLayout(dialog)

    name_edit: QLineEdit | None = None
    if name is not None:
        layout.addWidget(QLabel("Tên gợi nhớ (khi dán cookie trơn; dán dòng tài khoản thì lấy tên trong dòng)"))
        name_edit = QLineEdit(name)
        layout.addWidget(name_edit)

    hint = QLabel(
        "Dán dòng thông tin tài khoản như nơi bán gửi: <b>tên | email | link OTP | hatch_sess=...</b>"
        + ("" if single else " (nhiều dòng = thêm nhiều tài khoản một lần)")
        + ".<br>Hoặc dán cookie: JSON export từ Cookie-Editor / chuỗi name=value."
    )
    hint.setWordWrap(True)
    layout.addWidget(hint)
    editor = QPlainTextEdit()
    editor.setPlaceholderText("1501RN | ten@haiproxy.top | https://otp.haiproxy.top/read?email=...&key=... | hatch_sess=...")
    layout.addWidget(editor, 1)
    status = QLabel("")
    status.setWordWrap(True)
    layout.addWidget(status)
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
    buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Lưu và kiểm tra")
    buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("Hủy")
    layout.addWidget(buttons)

    parsed: dict[str, list[MuseAccountLine]] = {"items": []}

    def fail(message: str) -> bool:
        status.setStyleSheet(_ERROR_STYLE)
        status.setText(message)
        return False

    def read() -> list[MuseAccountLine]:
        text = editor.toPlainText().strip()
        if looks_like_account_lines(text):
            return parse_account_lines(text)
        default = name_edit.text().strip() if name_edit is not None else ""
        return [MuseAccountLine(name=default, specs=parse_cookies(text, MUSE_COOKIE_DOMAIN))]

    def validate() -> bool:
        parsed["items"] = []
        if not editor.toPlainText().strip():
            status.setText("")
            return False
        try:
            items = read()
        except CookieImportError as exc:
            return fail(str(exc))
        if single and len(items) != 1:
            return fail(f"Đọc được {len(items)} tài khoản; cập nhật cookie chỉ dán một tài khoản.")
        missing = [item.name or "?" for item in items if not item.has_cookie(session_cookie)]
        if missing:
            return fail(f"Thiếu cookie {session_cookie} (phiên đăng nhập) ở: {', '.join(missing)}.")
        now = time.time()
        expired = [item.name for item in items if 0 < cookie_expiry(item.specs, session_cookie) < now]
        if expired:
            return fail(f"{session_cookie} đã hết hạn ở: {', '.join(expired)}.")
        names = ", ".join(item.name or "(tên trong ô trên)" for item in items[:6]) + (" ..." if len(items) > 6 else "")
        status.setStyleSheet(_OK_STYLE)
        status.setText(f"Đọc được {len(items)} tài khoản có {session_cookie}: {names}")
        parsed["items"] = items
        return True

    def accept() -> None:
        if not validate():
            if not status.text():
                fail("Dán thông tin tài khoản trước.")
            return
        dialog.accept()

    editor.textChanged.connect(validate)
    buttons.accepted.connect(accept)
    buttons.rejected.connect(dialog.reject)
    if dialog.exec() != QDialog.DialogCode.Accepted:
        return None
    items = parsed["items"]
    if name_edit is not None:
        for item in items:
            item.name = item.name or name_edit.text().strip()
    return items
