"""Hộp thoại "Thêm nhanh" tài khoản Muse: dán dòng thông tin tài khoản nơi bán gửi
(`tên | email | link OTP`, cookie hatch_sess tùy chọn), một dòng hoặc cả danh sách. Tên tài khoản do tool tự đặt (Muse-n)."""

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
        "Dán thông tin tài khoản như nơi bán gửi, mỗi dòng một tài khoản: <b>tên | email | link OTP</b> "
        "(cookie <code>hatch_sess=...</code> dán thêm nếu có cũng được).<br>"
        "Link OTP nhận cả giao diện <b>tempmail.plus</b> (vd. https://tempmail.plus/en/?ten@mailto.plus) "
        "lẫn link đọc mã dạng JSON. Tên tự đặt Muse-1, Muse-2... nối tiếp danh sách. "
        "Email đã có trong tool thì chỉ cập nhật. Chưa đăng nhập / cookie hết hạn thì tool tự đăng nhập bằng email + link OTP."
    )
    hint.setWordWrap(True)
    layout.addWidget(hint)
    editor = QPlainTextEdit()
    editor.setPlaceholderText("47TM | ten@mailto.plus | https://tempmail.plus/en/?ten@mailto.plus")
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
        # Mỗi tài khoản phải đăng nhập được: hoặc có cookie phiên (dùng ngay), hoặc có link OTP (tool tự đăng nhập lấy cookie).
        no_login = [item.name or "?" for item in items if not item.has_cookie(session_cookie) and not item.otp_url]
        if no_login:
            return fail(f"Cần cookie {session_cookie} hoặc link OTP (để tự đăng nhập) ở: {', '.join(no_login)}.")
        now = time.time()
        # Cookie hết hạn chỉ chặn khi không có link OTP; có link OTP thì hết hạn tool tự đăng nhập lại.
        expired = [item.name for item in items if not item.otp_url and 0 < cookie_expiry(item.specs, session_cookie) < now]
        if expired:
            return fail(f"{session_cookie} đã hết hạn (và không có link OTP) ở: {', '.join(expired)}.")
        with_cookie = sum(1 for item in items if item.has_cookie(session_cookie))
        otp_only = sum(1 for item in items if item.otp_url and not item.has_cookie(session_cookie))
        names = ", ".join(item.email for item in items[:5]) + (" ..." if len(items) > 5 else "")
        detail = ", ".join(p for p in (f"{with_cookie} có cookie" if with_cookie else "",
                                       f"{otp_only} tự đăng nhập bằng OTP" if otp_only else "") if p)
        status.setStyleSheet(_OK_STYLE)
        status.setText(f"Đọc được {len(items)} tài khoản ({detail}): {names}")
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
