"""Nạp cookie Envato (file .txt hoặc dán tay) vào profile browser Envato (một tài khoản, không xoay vòng)."""

from __future__ import annotations

import hashlib
import os
import tempfile
import time
from pathlib import Path

from PySide6.QtCore import QFileSystemWatcher, QObject, QTimer, Signal
from PySide6.QtNetwork import QNetworkCookie

from infrastructure.browser.controller import BrowserController
from infrastructure.browser.cookie_import import (
    CookieImportError,
    CookieSpec,
    cookie_expiry,
    import_cookies,
    parse_cookies,
    serialize_cookies_json,
)
from providers.stock.envato.session_store import COOKIE_DOMAIN, SESSION_COOKIES, SSO_COOKIE, EnvatoSessionStore

# Sau khi nạp, cookieRemoved/cookieAdded do chính lệnh nạp gây ra: không ghi log trong khoảng này.
_IMPORT_QUIET_MS = 3000
_EXPORT_SETTLE_MS = 1000

_SAME_SITE_EXPORT = {
    QNetworkCookie.SameSite.Default: "unspecified",
    QNetworkCookie.SameSite.None_: "no_restriction",
    QNetworkCookie.SameSite.Lax: "lax",
    QNetworkCookie.SameSite.Strict: "strict",
}


def _fingerprint(value: str) -> str:
    """Nhận diện token trong log mà không lộ giá trị."""
    return hashlib.sha1(value.encode()).hexdigest()[:8] if value else "-"


class EnvatoSessionManager(QObject):
    changed = Signal()
    log_message = Signal(str, str)
    # Vừa ghi cookie mới vào profile: cửa sổ chính tải lại Envato và kiểm tra đăng nhập.
    cookies_imported = Signal()
    # (thành công, thông báo). Cookie không bao giờ được đưa vào signal/log.
    export_finished = Signal(bool, str)

    def __init__(self, store: EnvatoSessionStore, browser: BrowserController, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.store = store
        self.browser = browser
        # Đang search/download trên browser Envato thì không nạp (tải lại trang làm hỏng job): để sau.
        self.is_busy = lambda: False
        self._watcher = QFileSystemWatcher(self)
        self._watcher.fileChanged.connect(self._on_file_changed)
        # Trình soạn thảo ghi file nhiều lần liên tiếp: chờ yên rồi mới nạp.
        self._debounce = QTimer(self)
        self._debounce.setSingleShot(True)
        self._debounce.setInterval(1500)
        self._debounce.timeout.connect(self._reload_if_changed)
        self._quiet_until = 0.0
        # Qt có thể không phát lại cookieAdded cho cookie đã nạp sẵn khi gọi
        # loadAllCookies(). Giữ cache liên tục từ lúc manager khởi tạo để export đủ.
        self._known_cookies: dict[tuple[str, str, str], CookieSpec] = {}
        self._export_path: Path | None = None
        self._export_cookies: dict[tuple[str, str, str], CookieSpec] = {}
        self._export_timer = QTimer(self)
        self._export_timer.setSingleShot(True)
        self._export_timer.setInterval(_EXPORT_SETTLE_MS)
        self._export_timer.timeout.connect(self._finish_export)
        # Theo dõi cookie đăng nhập để biết phiên mất vì Envato xóa/đổi token hay vì app.
        store_ = browser.profile.cookieStore()
        store_.cookieAdded.connect(lambda cookie: self._on_cookie(cookie, added=True))
        store_.cookieRemoved.connect(lambda cookie: self._on_cookie(cookie, added=False))
        store_.cookieAdded.connect(lambda cookie: self._remember_cookie(cookie, added=True))
        store_.cookieRemoved.connect(lambda cookie: self._remember_cookie(cookie, added=False))
        store_.loadAllCookies()
        self._watch_current()

    @property
    def session(self):
        return self.store.session

    # ---------- nạp ----------

    def load_file(self, path: str) -> bool:
        """Đọc file cookie và ghi vào profile (thay toàn bộ cookie cũ). False nếu lỗi."""
        file_path = Path(path)
        try:
            text = file_path.read_text(encoding="utf-8-sig", errors="replace")
            specs = parse_cookies(text, COOKIE_DOMAIN)
        except OSError as exc:
            self.log_message.emit("ERROR", f"Không đọc được file cookie Envato: {exc}")
            return False
        except CookieImportError as exc:
            self.log_message.emit("ERROR", f"File cookie Envato không hợp lệ: {exc}")
            return False
        session = self.store.session
        session.cookie_file = str(file_path.resolve())
        session.file_mtime = file_path.stat().st_mtime
        self._apply(specs, file_path.name)
        self._watch_current()
        return True

    def load_specs(self, specs: list[CookieSpec]) -> None:
        """Cookie dán tay: bỏ liên kết file (không để file cũ tự nạp đè lên)."""
        self.session.cookie_file = ""
        self.session.file_mtime = 0.0
        self._watch_current()
        self._apply(specs, "cookie dán tay")

    # ---------- xuất ----------

    def export_file(self, path: str) -> bool:
        """Xuất bất đồng bộ cookie Envato hiện có trong profile sang JSON."""
        if self._export_path is not None:
            self.log_message.emit("WARN", "Đang xuất cookie Envato, hãy chờ xong.")
            return False
        self._export_path = Path(path)
        self._export_cookies = dict(self._known_cookies)
        # loadAllCookies phát cookieAdded cho từng cookie và không có signal completed;
        # chốt file sau khi luồng signal đã yên trong một khoảng ngắn.
        self._export_timer.start()
        self.browser.profile.cookieStore().loadAllCookies()
        return True

    @staticmethod
    def _cookie_spec(cookie: QNetworkCookie) -> CookieSpec | None:
        domain = cookie.domain()
        bare_domain = domain.lower().lstrip(".")
        if bare_domain != "envato.com" and not bare_domain.endswith(".envato.com"):
            return None
        name = bytes(cookie.name()).decode(errors="replace")
        path = cookie.path() or "/"
        expires = cookie.expirationDate()
        return CookieSpec(
            name=name,
            value=bytes(cookie.value()).decode(errors="replace"),
            domain=domain,
            path=path,
            secure=cookie.isSecure(),
            http_only=cookie.isHttpOnly(),
            host_only=not domain.startswith("."),
            same_site=_SAME_SITE_EXPORT.get(cookie.sameSitePolicy(), "unspecified"),
            expires=float(expires.toSecsSinceEpoch()) if expires.isValid() else None,
        )

    @staticmethod
    def _cookie_key(spec: CookieSpec) -> tuple[str, str, str]:
        return spec.domain, spec.path, spec.name

    def _remember_cookie(self, cookie: QNetworkCookie, *, added: bool) -> None:
        if self._export_path is not None:
            # Chờ tất cả cookie trong profile phát xong, kể cả cookie ngoài Envato.
            self._export_timer.start()
        spec = self._cookie_spec(cookie)
        if spec is None:
            return
        key = self._cookie_key(spec)
        if added:
            self._known_cookies[key] = spec
            if self._export_path is not None:
                self._export_cookies[key] = spec
        else:
            self._known_cookies.pop(key, None)
            if self._export_path is not None:
                self._export_cookies.pop(key, None)

    def _finish_export(self) -> None:
        path = self._export_path
        specs = sorted(self._export_cookies.values(), key=lambda item: (item.domain, item.path, item.name))
        self._export_path = None
        self._export_cookies.clear()
        if path is None:
            return
        if not specs:
            message = "Không tìm thấy cookie Envato trong profile. Hãy đăng nhập rồi thử lại."
            self.log_message.emit("WARN", message)
            self.export_finished.emit(False, message)
            return
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            # Ghi cùng thư mục rồi replace để không để lại file cookie dở dang.
            fd, temp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
            try:
                with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
                    stream.write(serialize_cookies_json(specs))
                os.chmod(temp_name, 0o600)
                os.replace(temp_name, path)
            except Exception:
                try:
                    os.unlink(temp_name)
                except OSError:
                    pass
                raise
        except OSError as exc:
            message = f"Không ghi được file cookie Envato: {exc}"
            self.log_message.emit("ERROR", message)
            self.export_finished.emit(False, message)
            return
        message = f"Đã xuất {len(specs)} cookie Envato vào {path.name}."
        self.log_message.emit("INFO", message)
        self.export_finished.emit(True, message)

    def _apply(self, specs: list[CookieSpec], source: str) -> None:
        specs = [spec for spec in specs if "envato" in spec.domain.lower()] or specs
        # Seed ngay, không phụ thuộc cookieAdded có được Qt phát lại hay không.
        self._known_cookies = {self._cookie_key(spec): spec for spec in specs}
        self._quiet_until = time.time() + _IMPORT_QUIET_MS / 1000
        import_cookies(self.browser.profile, specs, clear_existing=True)
        session = self.store.session
        session.imported_at = time.time()
        session.cookie_count = len(specs)
        session.cookie_expires = next((cookie_expiry(specs, name) for name in SESSION_COOKIES if cookie_expiry(specs, name)), 0.0)
        session.has_sso = any(spec.name == SSO_COOKIE for spec in specs)
        self.store.save()
        token = next((spec.value for spec in specs if spec.name in SESSION_COOKIES), "")
        detail = f", {SESSION_COOKIES[0]}#{_fingerprint(token)}" if token else f", KHÔNG có {SESSION_COOKIES[0]}"
        self.log_message.emit("INFO", f"Đã nạp {len(specs)} cookie Envato từ {source}{detail}.")
        if not session.has_sso:
            self.log_message.emit(
                "WARN",
                f"Thiếu cookie {SSO_COOKIE} của account.envato.com: Envato sẽ đăng xuất khi xác thực lại. "
                "Export thêm cookie ở tab account.envato.com rồi ghép cả hai vào cùng file.",
            )
        self.changed.emit()
        self.cookies_imported.emit()

    def reload(self) -> bool:
        path = self.session.file_path()
        if path is None:
            return False
        if not path.is_file():
            self.log_message.emit("WARN", f"Không thấy file cookie Envato: {path}")
            self.changed.emit()
            return False
        return self.load_file(str(path))

    def set_auto_reload(self, enabled: bool) -> None:
        self.session.auto_reload = enabled
        self.store.save()

    def reload_if_changed_on_start(self) -> bool:
        """Lúc mở app: file đã sửa từ lần nạp trước thì nạp lại (không phát cookies_imported: app tự mở Envato sau đó)."""
        if not (self.session.auto_reload and self.session.file_changed()):
            return False
        self.blockSignals(True)
        try:
            ok = self.reload()
        finally:
            self.blockSignals(False)
        self.changed.emit()
        if ok:
            self.log_message.emit("INFO", "File cookie Envato đã thay đổi từ lần trước, đã nạp lại.")
        return ok

    # ---------- theo dõi cookie đăng nhập ----------

    def _on_cookie(self, cookie: QNetworkCookie, added: bool) -> None:
        name = bytes(cookie.name()).decode(errors="replace")
        if name not in SESSION_COOKIES or time.time() < self._quiet_until:
            return
        token = _fingerprint(bytes(cookie.value()).decode(errors="replace"))
        if added:
            expires = cookie.expirationDate()
            until = expires.toString("dd/MM/yyyy HH:mm") if expires.isValid() else "phiên"
            if expires.isValid() and expires.toSecsSinceEpoch() < time.time():
                self.log_message.emit("WARN", f"Envato gửi {name}#{token} đã hết hạn ({until}): server đăng xuất phiên này.")
            else:
                self.log_message.emit("INFO", f"Envato cấp {name}#{token} mới (hạn {until}).")
        else:
            # Chromium báo "removed" cả khi cookie bị ghi đè (đi kèm "cấp mới" ngay sau đó).
            self.log_message.emit("INFO", f"Cookie {name}#{token} bị gỡ khỏi browser (Envato xóa hoặc thay token).")

    # ---------- theo dõi file ----------

    def _watch_current(self) -> None:
        if self._watcher.files():
            self._watcher.removePaths(self._watcher.files())
        path = self.session.file_path()
        if path is not None and path.is_file():
            self._watcher.addPath(str(path))

    def _on_file_changed(self, path: str) -> None:
        # Một số trình soạn thảo ghi bằng cách xóa rồi tạo lại file: thêm lại để còn theo dõi.
        if path not in self._watcher.files() and Path(path).is_file():
            self._watcher.addPath(path)
        if self.session.auto_reload:
            self._debounce.start()

    def _reload_if_changed(self) -> None:
        if not self.session.file_changed():
            return
        if self.is_busy():
            self.log_message.emit("WARN", "File cookie Envato vừa đổi nhưng đang search/download: nạp lại sau khi xong.")
            self._debounce.start(15000)
            return
        self.log_message.emit("INFO", "File cookie Envato vừa thay đổi, đang nạp lại.")
        self.reload()
