"""Nạp cookie do người dùng dán (JSON từ Cookie-Editor/EditThisCookie hoặc chuỗi header) vào profile WebEngine."""

from __future__ import annotations

import json
from dataclasses import dataclass

from PySide6.QtCore import QByteArray, QDateTime, QUrl
from PySide6.QtNetwork import QNetworkCookie
from PySide6.QtWebEngineCore import QWebEngineProfile

_SAME_SITE = {
    "lax": QNetworkCookie.SameSite.Lax,
    "strict": QNetworkCookie.SameSite.Strict,
    "no_restriction": QNetworkCookie.SameSite.None_,
    "none": QNetworkCookie.SameSite.None_,
}


class CookieImportError(ValueError):
    pass


@dataclass
class CookieSpec:
    name: str
    value: str
    domain: str
    path: str = "/"
    secure: bool = True
    http_only: bool = False
    host_only: bool = False
    same_site: str = ""
    expires: float | None = None  # Unix giây; None = cookie phiên (profile ép lưu lâu dài).


def parse_cookies(text: str, default_domain: str) -> list[CookieSpec]:
    """Đọc JSON (mảng cookie export từ extension) hoặc chuỗi `a=b; c=d`."""
    text = text.strip()
    if not text:
        raise CookieImportError("Chưa dán cookie.")
    if text[0] in "[{":
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            raise CookieImportError(f"JSON cookie không hợp lệ: {exc}") from exc
        if isinstance(data, dict):
            data = data.get("cookies", [data])
        if not isinstance(data, list):
            raise CookieImportError("JSON cookie phải là một mảng.")
        specs = [_spec_from_json(item, default_domain) for item in data if isinstance(item, dict)]
    else:
        specs = _specs_from_header(text, default_domain)
    if not specs:
        raise CookieImportError("Không đọc được cookie nào.")
    return specs


def _spec_from_json(item: dict, default_domain: str) -> CookieSpec:
    name = str(item.get("name") or "").strip()
    if not name:
        raise CookieImportError("Có cookie thiếu trường name.")
    domain = str(item.get("domain") or default_domain).strip()
    host_only = bool(item.get("hostOnly", False))
    if host_only:
        domain = domain.lstrip(".")
    expires = item.get("expirationDate", item.get("expires"))
    if item.get("session") or not isinstance(expires, (int, float)) or expires <= 0:
        expires = None
    return CookieSpec(
        name=name,
        value=str(item.get("value") or ""),
        domain=domain,
        path=str(item.get("path") or "/"),
        secure=bool(item.get("secure", True)),
        http_only=bool(item.get("httpOnly", False)),
        host_only=host_only,
        same_site=str(item.get("sameSite") or "").lower(),
        expires=float(expires) if expires is not None else None,
    )


def _specs_from_header(text: str, default_domain: str) -> list[CookieSpec]:
    if text.lower().startswith("cookie:"):
        text = text[len("cookie:"):]
    specs = []
    for part in text.split(";"):
        name, sep, value = part.strip().partition("=")
        if sep and name.strip():
            specs.append(CookieSpec(name=name.strip(), value=value.strip(), domain=default_domain))
    return specs


def cookie_expiry(specs: list[CookieSpec], name: str) -> float:
    """Hạn (Unix giây) của cookie `name`; 0 nếu không có hoặc là cookie phiên."""
    return next((spec.expires or 0.0 for spec in specs if spec.name == name), 0.0)


def import_cookies(profile: QWebEngineProfile, specs: list[CookieSpec], *, clear_existing: bool) -> int:
    """Ghi cookie vào profile; trả về số cookie đã ghi. Lệnh xóa/ghi chạy theo thứ tự gọi."""
    store = profile.cookieStore()
    if clear_existing:
        store.deleteAllCookies()
    for spec in specs:
        cookie = QNetworkCookie(QByteArray(spec.name.encode()), QByteArray(spec.value.encode()))
        # Domain rỗng + origin = cookie host-only; đặt domain thì Chromium biến thành cookie cho cả subdomain.
        if not spec.host_only:
            cookie.setDomain(spec.domain)
        cookie.setPath(spec.path)
        cookie.setSecure(spec.secure)
        cookie.setHttpOnly(spec.http_only)
        if spec.same_site in _SAME_SITE:
            cookie.setSameSitePolicy(_SAME_SITE[spec.same_site])
        if spec.expires is not None:
            cookie.setExpirationDate(QDateTime.fromSecsSinceEpoch(int(spec.expires)))
        origin = QUrl(f"https://{spec.domain.lstrip('.')}/")
        store.setCookie(cookie, origin)
    return len(specs)
