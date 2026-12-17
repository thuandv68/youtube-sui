"""Hộp thoại "Thêm nhanh" tài khoản Muse: dán dòng thông tin tài khoản nơi bán gửi
(`mã | email | link OTP | hatch_sess=...`), một dòng hoặc cả danh sách. Tên tài khoản do tool tự đặt (Muse-n)."""

from __future__ import annotations

import time

from PySide6.QtWidgets import QDialog, QDialogButtonBox, QLabel, QPlainTextEdit, QVBoxLayout, QWidget

from infrastructure.browser.cookie_import import CookieImportError, cookie_expiry
from providers.muse.account_line import MuseAccountLine, parse_account_lines

_OK_STYLE = "color:#4ade80;"
_ERROR_STYLE = "color:#f87171;"


def ask_muse_accounts(
    parent: QWidget,
    title: str,
    *,
    session_cookie: str,
) -> list[MuseAccountLine] | None:
    """Trả về các tài khoản đọc được (mỗi tài khoản có email + cookie phiên), None nếu hủy."""
    dialog = QDialog(parent)
    dialog.setWindowTitle(title)
    dialog.resize(680, 460)
    layout = QVBoxLayout(dialog)

    hint = QLabel(
        "Dán thông tin tài khoản như nơi bán gửi, mỗi dòng một tài khoản: <b>mã | email | link OTP | hatch_sess=...</b><br>"
        "Tên tự đặt Muse-1, Muse-2... nối tiếp danh sách. Email đã có trong tool thì chỉ cập nhật cookie. "
        "Cookie hết hạn thì tool tự đăng nhập lại bằng email + link OTP."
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
    buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Thêm và kiểm tra")
    buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("Hủy")
    layout.addWidget(buttons)

    parsed: dict[str, list[MuseAccountLine]] = {"items": []}

    def fail(message: str) -> bool:
        status.setStyleSheet(_ERROR_STYLE)
        status.setText(message)
        return False

    def validate() -> bool:
        parsed["items"] = []
        if not editor.toPlainText().strip():
            status.setText("")
            return False
        try:
            items = parse_account_lines(editor.toPlainText())
        except CookieImportError as exc:
            return fail(str(exc))
        no_email = [item.name or "?" for item in items if not item.email]
        if no_email:
            return fail(f"Thiếu email ở: {', '.join(no_email)}.")
        emails = [item.email.lower() for item in items]
        dupes = sorted({e for e in emails if emails.count(e) > 1})
        if dupes:
            return fail(f"Trùng email trong danh sách: {', '.join(dupes)}.")
        missing = [item.name or "?" for item in items if not item.has_cookie(session_cookie)]
        if missing:
            return fail(f"Thiếu cookie {session_cookie} (phiên đăng nhập) ở: {', '.join(missing)}.")
        now = time.time()
        expired = [item.name for item in items if 0 < cookie_expiry(item.specs, session_cookie) < now]
        if expired:
            return fail(f"{session_cookie} đã hết hạn ở: {', '.join(expired)}.")
        names = ", ".join(item.email for item in items[:5]) + (" ..." if len(items) > 5 else "")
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
    return parsed["items"]
