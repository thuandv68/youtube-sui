"""Xóa dữ liệu trang của một số domain trong profile browser nhúng, giữ đăng nhập tài khoản.

Tương đương người dùng vào Chrome "Xóa dữ liệu trang web" cho riêng các domain đó:
- cookie có domain thuộc danh sách (vd. flow.google.com, labs.google); cookie của google.com /
  accounts.google.com (phiên đăng nhập Google) được giữ nguyên;
- localStorage, sessionStorage, IndexedDB, Cache Storage, service worker của từng origin (chạy JS
  trên một trang nhẹ cùng origin vì QtWebEngine không có API xóa storage theo origin);
- HTTP cache của cả profile (Qt không xóa cache theo domain).

Chỉ chạy khi người dùng bấm; không tự chạy khi Flow báo lỗi.

QtWebEngine không liệt kê được cookie đã lưu trên đĩa (loadAllCookies() chỉ báo cookie mới đặt
trong phiên), nên danh sách cookie cần xóa gồm: ảnh chụp từ file `Cookies` (SQLite) của profile lúc
tạo cleaner, trước khi Chromium mở/khóa file (chỉ đọc domain/tên/path, không đọc giá trị), cộng
các cookie được đặt/xóa trong phiên qua cookieAdded/cookieRemoved.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QObject, QTimer, QUrl
from PySide6.QtNetwork import QNetworkCookie
from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile

STORAGE_TIMEOUT_MS = 20000
CACHE_CLEAR_TIMEOUT_MS = 30000

_CLEAR_STORAGE_JS = r"""
(async () => {
  const done = { local: 0, session: 0, idb: 0, caches: 0, sw: 0, errors: [] };
  try { done.local = localStorage.length; localStorage.clear(); } catch (e) { done.errors.push('local:' + e); }
  try { done.session = sessionStorage.length; sessionStorage.clear(); } catch (e) { done.errors.push('session:' + e); }
  try {
    const dbs = indexedDB.databases ? await indexedDB.databases() : [];
    for (const db of dbs) { if (db.name) { indexedDB.deleteDatabase(db.name); done.idb++; } }
  } catch (e) { done.errors.push('idb:' + e); }
  try {
    for (const key of await caches.keys()) { await caches.delete(key); done.caches++; }
  } catch (e) { done.errors.push('caches:' + e); }
  try {
    for (const reg of await navigator.serviceWorker.getRegistrations()) { await reg.unregister(); done.sw++; }
  } catch (e) { done.errors.push('sw:' + e); }
  window.__ytsClearResult = JSON.stringify(done);
})();
"""


def _domain_matches(cookie_domain: str, domains: tuple[str, ...]) -> bool:
    host = cookie_domain.lstrip(".").lower()
    return any(host == domain or host.endswith("." + domain) for domain in domains)


def _read_cookie_keys(cookie_db: Path, domains: tuple[str, ...]) -> set[tuple[str, str, str]]:
    """(host_key, name, path) của cookie thuộc `domains` trong file Cookies; lỗi/khóa → rỗng."""
    if not cookie_db.is_file():
        return set()
    try:
        con = sqlite3.connect(f"file:{cookie_db.as_posix()}?mode=ro", uri=True, timeout=1)
        try:
            rows = con.execute("select host_key, name, path from cookies").fetchall()
        finally:
            con.close()
    except sqlite3.Error:
        return set()
    return {(str(host), str(name), str(path)) for host, name, path in rows if _domain_matches(str(host), domains)}


def _cookie_key(cookie: QNetworkCookie) -> tuple[str, str, str]:
    return (cookie.domain(), bytes(cookie.name()).decode("utf-8", "replace"), cookie.path() or "/")


class SiteDataCleaner(QObject):
    """Xóa cookie + storage + HTTP cache cho các domain; gọi `on_done(tóm tắt)` khi xong.

    Tạo ngay sau khi tạo profile (trước khi tải trang) để còn đọc được file Cookies.
    """

    def __init__(self, profile: QWebEngineProfile, domains: tuple[str, ...], origins: tuple[str, ...],
                 parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.profile = profile
        self.domains = tuple(domain.lower() for domain in domains)
        self.origins = origins
        self._cookies = _read_cookie_keys(Path(profile.persistentStoragePath()) / "Cookies", self.domains)
        store = profile.cookieStore()
        store.cookieAdded.connect(self._on_cookie_added)
        store.cookieRemoved.connect(lambda cookie: self._cookies.discard(_cookie_key(cookie)))
        self._summary: list[str] = []
        self._on_done: Callable[[str], None] | None = None
        self._page: QWebEnginePage | None = None
        self._pending_origins: list[str] = []
        self.running = False

    def clear(self, on_done: Callable[[str], None]) -> None:
        if self.running:
            return
        self.running = True
        self._on_done = on_done
        self._summary = []
        # Storage trước rồi mới xóa cookie: trang robots.txt tải lúc xóa storage có thể đặt lại cookie.
        self._pending_origins = list(self.origins)
        self._page = QWebEnginePage(self.profile, self)
        self._page.loadFinished.connect(self._on_origin_loaded)
        self._next_origin()

    @property
    def cookie_names(self) -> list[str]:
        return sorted(f"{host}:{name}" for host, name, _ in self._cookies)

    def _on_cookie_added(self, cookie: QNetworkCookie) -> None:
        if _domain_matches(cookie.domain(), self.domains):
            self._cookies.add(_cookie_key(cookie))

    def _delete_cookies(self) -> None:
        store = self.profile.cookieStore()
        count = len(self._cookies)
        for host, name, path in list(self._cookies):
            cookie = QNetworkCookie(name.encode())
            cookie.setDomain(host)
            cookie.setPath(path)
            # Cookie host-only (domain không có dấu chấm đầu) cần origin để Chromium khớp đúng.
            store.deleteCookie(cookie, QUrl(f"https://{host.lstrip('.')}/"))
        self._cookies.clear()
        self._summary.append(f"{count} cookie")
        self._finish()

    def _next_origin(self) -> None:
        if not self._pending_origins:
            self._delete_cookies()
            return
        origin = self._pending_origins[0]
        # Trang nhẹ cùng origin: chỉ cần document của origin để chạy JS xóa storage.
        self._page.load(QUrl(origin.rstrip("/") + "/robots.txt"))
        QTimer.singleShot(STORAGE_TIMEOUT_MS, lambda o=origin: self._origin_timeout(o))

    def _origin_timeout(self, origin: str) -> None:
        if self._pending_origins and self._pending_origins[0] == origin:
            self._summary.append(f"{origin}: quá thời gian")
            self._pending_origins.pop(0)
            self._next_origin()

    def _on_origin_loaded(self, ok: bool) -> None:
        if not self._pending_origins:
            return
        origin = self._pending_origins[0]
        page = self._page
        page.runJavaScript(_CLEAR_STORAGE_JS, 0)

        def read_result(attempt: int = 0) -> None:
            def on_result(raw) -> None:
                if raw or attempt >= 20:
                    if self._pending_origins and self._pending_origins[0] == origin:
                        self._summary.append(f"{origin}: {raw or 'không đọc được kết quả'}")
                        self._pending_origins.pop(0)
                        self._next_origin()
                    return
                QTimer.singleShot(250, lambda: read_result(attempt + 1))

            page.runJavaScript("window.__ytsClearResult || ''", 0, on_result)

        read_result()

    def _finish(self) -> None:
        if self._page is not None:
            self._page.deleteLater()
            self._page = None
        # Trang tải trong lúc Qt đang xóa cache bị treo: chỉ báo xong khi Qt báo xóa cache xong.
        self.profile.clearHttpCacheCompleted.connect(self._on_cache_cleared)
        QTimer.singleShot(CACHE_CLEAR_TIMEOUT_MS, self._on_cache_cleared)
        self.profile.clearHttpCache()

    def _on_cache_cleared(self) -> None:
        if not self.running:
            return
        try:
            self.profile.clearHttpCacheCompleted.disconnect(self._on_cache_cleared)
        except (RuntimeError, TypeError):
            pass
        self._summary.append("HTTP cache")
        self.running = False
        if self._on_done is not None:
            self._on_done("; ".join(self._summary))
