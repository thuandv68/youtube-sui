"""Nạp cookie do người dùng dán (JSON từ Cookie-Editor/EditThisCookie hoặc chuỗi header) vào profile WebEngine."""

from __future__ import annotations

import json
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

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


def serialize_cookies_json(specs: Iterable[CookieSpec]) -> str:
    """Xuất cookie theo JSON tương thích Cookie-Editor và ``parse_cookies``.

    JSON giữ được host-only, SameSite và HttpOnly; cookies.txt/Netscape không giữ
    đủ các thuộc tính này nên không phù hợp để chuyển nguyên phiên đăng nhập.
    """
    items = []
    for spec in specs:
        item = {
            "domain": spec.domain,
            "hostOnly": spec.host_only,
            "httpOnly": spec.http_only,
            "name": spec.name,
            "path": spec.path,
            "sameSite": spec.same_site or "unspecified",
            "secure": spec.secure,
            "session": spec.expires is None,
            "value": spec.value,
        }
        if spec.expires is not None:
            item["expirationDate"] = spec.expires
        items.append(item)
    return json.dumps(items, ensure_ascii=False, indent=2) + "\n"


def parse_cookies(text: str, default_domain: str) -> list[CookieSpec]:
    """Đọc JSON (mảng cookie export từ extension), cookies.txt (Netscape) hoặc chuỗi `a=b; c=d`."""
    text = text.lstrip("﻿").strip()
    if not text:
        raise CookieImportError("Chưa dán cookie.")
    if _looks_netscape(text):
        specs = _specs_from_netscape(text)
    elif text[0] in "[{":
        specs = [_spec_from_json(item, default_domain) for item in _json_items(text)]
    else:
        specs = _specs_from_header(text, default_domain)
    if not specs:
        raise CookieImportError("Không đọc được cookie nào.")
    return specs


def _json_items(text: str) -> list[dict]:
    """Một hoặc nhiều JSON export nối tiếp nhau (vd. export ở tab app.envato.com rồi account.envato.com)."""
    decoder = json.JSONDecoder()
    items: list[dict] = []
    pos = 0
    while pos < len(text):
        try:
            data, pos = decoder.raw_decode(text, pos)
        except json.JSONDecodeError as exc:
            raise CookieImportError(f"JSON cookie không hợp lệ: {exc}") from exc
        if isinstance(data, dict):
            data = data.get("cookies", [data])
        if not isinstance(data, list):
            raise CookieImportError("JSON cookie phải là một mảng.")
        items.extend(item for item in data if isinstance(item, dict))
        while pos < len(text) and text[pos] in " \t\r\n,":
            pos += 1
    return items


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


_HTTP_ONLY_PREFIX = "#HttpOnly_"


def _looks_netscape(text: str) -> bool:
    """cookies.txt: dòng `domain<TAB>TRUE<TAB>path<TAB>secure<TAB>expires<TAB>name<TAB>value`, dòng `#` là chú thích."""
    first = text.splitlines()[0]
    return first.startswith("# Netscape HTTP Cookie File") or first.startswith("# HTTP Cookie File") or (
        first.count("\t") >= 6 and not first.lstrip().startswith(("[", "{"))
    )


def _specs_from_netscape(text: str) -> list[CookieSpec]:
    specs = []
    for raw in text.splitlines():
        line = raw.strip("\r\n")
        http_only = line.startswith(_HTTP_ONLY_PREFIX)
        if http_only:
            line = line[len(_HTTP_ONLY_PREFIX):]
        if not line.strip() or line.startswith("#"):
            continue
        parts = line.split("\t")
        if len(parts) < 7:
            raise CookieImportError(f"Dòng cookies.txt không đủ 7 cột: {raw[:60]}")
        domain, include_sub, path, secure, expires, name = (p.strip() for p in parts[:6])
        value = "\t".join(parts[6:]).strip()
        if not name:
            continue
        try:
            expiry = float(expires)
        except ValueError:
            expiry = 0.0
        # Cột 2 FALSE = cookie chỉ cho đúng host (không có dấu chấm đầu).
        host_only = include_sub.upper() != "TRUE" and not domain.startswith(".")
        specs.append(CookieSpec(
            name=name,
            value=value,
            domain=domain,
            path=path or "/",
            secure=secure.upper() == "TRUE",
            http_only=http_only,
            host_only=host_only,
            expires=expiry if expiry > 0 else None,
        ))
    return specs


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


def wipe_login(profile: QWebEngineProfile | None, data_dir: Path, rel: str) -> None:
    """Xóa ngay dữ liệu đăng nhập của tài khoản vừa xóa khỏi tool.

    Profile đang mở (`profile`): chỉ xóa được cookie, Chromium còn giữ thư mục nên store dọn ở lần mở app sau.
    Profile chưa mở trong phiên này (None): xóa luôn thư mục `data_dir/rel`.
    """
    if profile is not None:
        profile.cookieStore().deleteAllCookies()
        return
    path = (data_dir / rel).resolve()
    if data_dir.resolve() in path.parents:
        shutil.rmtree(path, ignore_errors=True)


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
