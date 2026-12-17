"""Đọc dòng thông tin tài khoản Muse do nơi bán tài khoản gửi, để thêm tài khoản chỉ bằng một lần dán.

Mỗi dòng một tài khoản, các trường ngăn bằng `|`, ví dụ:
    1501RN | user@haiproxy.top | https://otp.haiproxy.top/read?email=...&key=... | hatch_sess=938f...
Thứ tự trường không bắt buộc: trường có `@` là email, trường bắt đầu bằng http là link đọc OTP, trường có `name=value`
là cookie (chuỗi header, có thể nhiều cookie `a=b; c=d`), trường còn lại đầu tiên là tên gợi nhớ.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from infrastructure.browser.cookie_import import CookieImportError, CookieSpec, parse_cookies

MUSE_COOKIE_DOMAIN = ".muse.ai"
_EMAIL_RE = re.compile(r"^[^@\s|]+@[^@\s|]+\.[^@\s|]+$")


@dataclass
class MuseAccountLine:
    name: str
    email: str = ""
    otp_url: str = ""
    specs: list[CookieSpec] = field(default_factory=list)

    def has_cookie(self, cookie_name: str) -> bool:
        return any(spec.name == cookie_name for spec in self.specs)


def looks_like_account_lines(text: str) -> bool:
    return any("|" in line for line in text.splitlines())


def parse_account_line(line: str) -> MuseAccountLine:
    name = email = otp_url = ""
    specs: list[CookieSpec] = []
    for part in (p.strip() for p in line.split("|")):
        if not part:
            continue
        if not email and _EMAIL_RE.match(part):
            email = part
        elif not otp_url and part.lower().startswith(("http://", "https://")):
            otp_url = part
        elif "=" in part and not specs:
            specs = parse_cookies(part, MUSE_COOKIE_DOMAIN)
            for spec in specs:
                # Như cookie Muse thật (đọc từ profile đã đăng nhập): httpOnly, SameSite=Lax.
                spec.http_only, spec.same_site = True, spec.same_site or "lax"
        elif not name:
            name = part
    if not specs and not email:
        raise CookieImportError(f"Không thấy email hay cookie trong dòng: {line[:60]}")
    return MuseAccountLine(name=name or email.split("@")[0], email=email, otp_url=otp_url, specs=specs)


def parse_account_lines(text: str) -> list[MuseAccountLine]:
    """Mọi dòng không rỗng; lỗi ở dòng nào thì báo kèm số dòng."""
    result: list[MuseAccountLine] = []
    for number, line in enumerate(text.lstrip("﻿").splitlines(), 1):
        if not line.strip():
            continue
        try:
            result.append(parse_account_line(line))
        except CookieImportError as exc:
            raise CookieImportError(f"Dòng {number}: {exc}") from exc
    if not result:
        raise CookieImportError("Chưa dán thông tin tài khoản.")
    return result
