"""Quản lý nhiều tài khoản Muse: mỗi tài khoản một QWebEngineProfile; đọc hạn mức và tự xoay khi hết hạn mức tuần.

Hàng đợi Muse gọi `gate()` trước mỗi tin: đọc hạn mức tài khoản đang dùng (Cài đặt Muse, không tốn hạn mức),
hết hạn mức tuần thì chuyển sang tài khoản khác còn hạn mức tuần (theo thứ tự ưu tiên); mọi tài khoản hết tuần
mới dùng tokens. Sau khi chuyển luôn đọc lại hạn mức để chắc tài khoản mới dùng được.
"""

from __future__ import annotations

import time
from typing import Callable

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtWebEngineCore import QWebEngineProfile

from infrastructure.browser.controller import BrowserController
from infrastructure.browser.cookie_import import CookieSpec, cookie_expiry, import_cookies
from infrastructure.browser.identity import apply_chrome_identity
from providers.muse.account_store import (
    LEGACY_PROFILE,
    STATUS_READY,
    MuseAccount,
    MuseAccountStore,
    apply_usage,
    earliest_reset,
)
from providers.muse.muse_client import MUSE_NOT_LOGGED_IN, MuseClient

# Cookie phiên đăng nhập của Muse (Hatch); không có thì cookie dán vào không đăng nhập được.
SESSION_COOKIE = "hatch_sess"

GateCallback = Callable[[bool, str, bool], None]
# Muse trả cả batch không có video ("Không tìm thấy video", lỗi tạm khi chạy bằng tokens, thường tự hồi sau
# vài phút): tài khoản nghỉ chừng này rồi mới dùng lại; trong lúc đó dùng tài khoản khác hoặc chờ.
UNAVAILABLE_COOLDOWN_SECONDS = 8 * 60


def format_day(ts: float) -> str:
    return time.strftime("%d/%m", time.localtime(ts)) if ts else "?"


class MuseAccountManager(QObject):
    accounts_changed = Signal()
    log_message = Signal(str, str)

    def __init__(self, store: MuseAccountStore, browser: BrowserController, client: MuseClient, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.store = store
        self.browser = browser
        self.client = client
        # Profile tạo sẵn của tab Đăng nhập Muse chính là profile cũ (muse_profile): dùng lại, không tạo trùng.
        self._profiles: dict[str, QWebEngineProfile] = {LEGACY_PROFILE: browser.profile}
        self.busy = False
        # Đã báo "dùng tokens" cho tài khoản này: không báo lại mỗi tin.
        self._tokens_notice = ""
        # Tài khoản tạm nghỉ vì Muse không trả video (chỉ trong phiên chạy app): id → hết nghỉ lúc.
        self._cooldown: dict[str, float] = {}

    # ---------- profile / chuyển tài khoản ----------

    def profile_for(self, account: MuseAccount) -> QWebEngineProfile:
        profile = self._profiles.get(account.profile)
        if profile is None:
            path = self.store.profile_dir(account)
            profile = QWebEngineProfile(f"FootageFinderMuse_{account.id}", self)
            profile.setPersistentStoragePath(str(path))
            profile.setCachePath(str(path / "cache"))
            profile.setPersistentCookiesPolicy(QWebEngineProfile.PersistentCookiesPolicy.ForcePersistentCookies)
            apply_chrome_identity(profile)
            self._profiles[account.profile] = profile
        return profile

    def current(self) -> MuseAccount | None:
        return self.store.current()

    def activate_current(self) -> None:
        """Lúc mở app: trang Muse dùng profile của tài khoản đang chọn."""
        account = self.current()
        if account is not None:
            profile = self.profile_for(account)
            self.browser.set_profile(profile)
            self.client.set_profile(profile)

    def switch_to(self, account_id: str, reason: str = "") -> bool:
        account = self.store.get(account_id)
        if account is None:
            return False
        changed = account.id != self.store.current_id
        self.store.current_id = account.id
        self.store.save()
        profile = self.profile_for(account)
        self.browser.set_profile(profile)
        self.client.set_profile(profile)
        if changed:
            self.log_message.emit("INFO", f"Chuyển sang tài khoản Muse \"{account.name}\"{f' ({reason})' if reason else ''}.")
        self.accounts_changed.emit()
        return True

    # ---------- thêm / sửa / xóa ----------

    def add_account(self, name: str, specs: list[CookieSpec]) -> MuseAccount:
        account = self.store.add(name)
        self._write_cookies(account, specs)
        self.log_message.emit("INFO", f"Đã thêm tài khoản Muse \"{account.name}\" ({len(specs)} cookie).")
        self.accounts_changed.emit()
        return account

    def update_cookies(self, account_id: str, specs: list[CookieSpec]) -> None:
        account = self.store.get(account_id)
        if account is None:
            return
        self._write_cookies(account, specs)
        if account.id == self.store.current_id:
            # Trang đang mở giữ phiên cũ: tải lại để dùng cookie mới.
            self.client.reload()
        self.log_message.emit("INFO", f"Đã cập nhật cookie tài khoản Muse \"{account.name}\".")
        self.accounts_changed.emit()

    def _write_cookies(self, account: MuseAccount, specs: list[CookieSpec]) -> None:
        import_cookies(self.profile_for(account), specs, clear_existing=True)
        account.cookie_expires = cookie_expiry(specs, SESSION_COOKIE)
        account.cookie_invalid = False
        self.store.save()

    def rename(self, account_id: str, name: str) -> None:
        account = self.store.get(account_id)
        if account is not None and name.strip():
            account.name = name.strip()
            self.store.save()
            self.accounts_changed.emit()

    def reset_status(self, account_id: str) -> None:
        """Quên hạn mức/lỗi cookie đã ghi: lần chạy sau đọc lại từ Muse."""
        account = self.store.get(account_id)
        if account is not None:
            account.free_percent = account.tokens_percent = None
            account.free_reset_at = 0.0
            account.tokens_note = ""
            account.cookie_invalid = False
            self.store.save()
            self.accounts_changed.emit()

    def remove(self, account_id: str) -> None:
        account = self.store.get(account_id)
        if account is None:
            return
        was_current = account.id == self.store.current_id
        self.store.remove(account_id)
        if was_current and self.current() is not None:
            self.switch_to(self.store.current_id, "tài khoản cũ đã xóa")
        self.log_message.emit("INFO", f"Đã xóa tài khoản Muse \"{account.name}\" (dữ liệu đăng nhập xóa ở lần mở app sau).")
        self.accounts_changed.emit()

    def reorder(self, ids: list[str]) -> None:
        self.store.reorder(ids)
        self.accounts_changed.emit()

    def set_auto_rotate(self, enabled: bool) -> None:
        self.store.auto_rotate = enabled
        self.store.save()

    def set_enabled(self, account_id: str, enabled: bool) -> None:
        account = self.store.get(account_id)
        if account is not None and account.enabled != enabled:
            account.enabled = enabled
            self.store.save()
            self.accounts_changed.emit()

    def count_video(self) -> None:
        self.store.count_video(self.store.current_id)
        self.accounts_changed.emit()

    # ---------- tạm nghỉ ----------

    def report_unavailable(self) -> None:
        """Muse không trả video nào cho cả batch: tài khoản đang dùng nghỉ một lúc, batch sau dùng tài khoản khác."""
        account = self.current()
        if account is None:
            return
        until = time.time() + UNAVAILABLE_COOLDOWN_SECONDS
        self._cooldown[account.id] = until
        self.log_message.emit(
            "WARN",
            f"Tài khoản Muse \"{account.name}\" không trả video, tạm nghỉ tới {time.strftime('%H:%M', time.localtime(until))}.",
        )
        self.accounts_changed.emit()

    def cooling(self, account_id: str, now: float | None = None) -> bool:
        until = self._cooldown.get(account_id, 0.0)
        return until > (now if now is not None else time.time())

    def _wait_cooldown(self, callback: GateCallback, switched: bool) -> bool:
        """Còn tài khoản chỉ vướng tạm nghỉ: chờ tới lúc hết nghỉ sớm nhất rồi kiểm tra lại. False = không có."""
        now = time.time()
        waiting = [
            (self._cooldown[a.id], a) for a in self.store.accounts
            if a.enabled and self.cooling(a.id, now) and not a.cookie_invalid and (a.weekly_available(now) or a.tokens_available())
        ]
        if not waiting:
            return False
        until, account = min(waiting, key=lambda item: item[0])
        self.log_message.emit(
            "WARN",
            f"Mọi tài khoản Muse dùng được đang tạm nghỉ, chờ tới {time.strftime('%H:%M', time.localtime(until))} "
            f"rồi tạo tiếp bằng \"{account.name}\".",
        )

        def resume() -> None:
            if self.current() is None or self.current().id != account.id:
                self.switch_to(account.id, "hết tạm nghỉ")
            self.gate(lambda ok, message, changed: callback(ok, message, True))

        QTimer.singleShot(int(max(1.0, until - now + 1) * 1000), resume)
        return True

    # ---------- hạn mức ----------

    def check_current(self, callback: Callable[[MuseAccount | None, str], None]) -> None:
        """Đọc hạn mức tài khoản đang dùng và ghi lại; callback(account, lỗi)."""
        account = self.current()
        if account is None:
            callback(None, "Chưa có tài khoản Muse nào")
            return

        def on_usage(rows, error: str) -> None:
            if self.store.get(account.id) is None:
                callback(None, "Tài khoản đã bị xóa")
                return
            if rows is None:
                if self.client.state == MUSE_NOT_LOGGED_IN:
                    account.cookie_invalid = True
                    self.store.save()
                    self.log_message.emit("WARN", f"Tài khoản Muse \"{account.name}\" chưa đăng nhập (cookie hết hiệu lực?).")
                self.accounts_changed.emit()
                callback(account, error)
                return
            account.cookie_invalid = False
            apply_usage(account, rows, time.time())
            self.store.save()
            self.log_message.emit("INFO", f"Hạn mức Muse \"{account.name}\": {self.describe_usage(account)}.")
            self.accounts_changed.emit()
            callback(account, "")

        self.client.read_usage(on_usage)

    def refresh_after_run(self) -> None:
        """Hàng đợi Muse vừa dừng: đọc lại hạn mức/token tài khoản đang dùng (batch cuối chưa được trừ trên bảng).

        Trong lúc tạo, gate() đã đọc trước mỗi tin nên bảng cập nhật theo từng batch.
        """
        if self.busy or self.current() is None:
            return
        self.check_current(lambda account, error: None)

    def check_all(self, done: Callable[[], None] | None = None) -> None:
        """Lần lượt mở từng tài khoản đọc hạn mức, xong quay về tài khoản ban đầu."""
        if self.busy:
            return
        self.busy = True
        start_id = self.store.current_id
        queue = [a.id for a in self.store.accounts]

        def step() -> None:
            while queue and self.store.get(queue[0]) is None:
                queue.pop(0)
            if not queue:
                if self.store.get(start_id) is not None:
                    self.switch_to(start_id)
                self.busy = False
                self.accounts_changed.emit()
                if done:
                    done()
                return
            self.switch_to(queue.pop(0))
            self.check_current(lambda account, error: step())

        step()

    def gate(self, callback: GateCallback) -> None:
        """Trước mỗi tin: callback(ok, thông báo, đã đổi tài khoản). Hết sạch hạn mức thì ok=False."""
        if not self.store.accounts:
            callback(True, "", False)
            return
        if not self.store.auto_rotate:
            current = self.current()
            if current is not None and self.cooling(current.id):
                until = self._cooldown[current.id]
                self.log_message.emit("WARN", f"Tài khoản Muse \"{current.name}\" đang tạm nghỉ, chờ tới {time.strftime('%H:%M', time.localtime(until))}.")
                QTimer.singleShot(int(max(1.0, until - time.time() + 1) * 1000), lambda: callback(True, "", True))
                return
            callback(True, "", False)
            return
        if not any(a.enabled for a in self.store.accounts):
            callback(False, "Chưa chọn tài khoản Muse nào để xoay vòng (tick ô ở cột # trong danh sách tài khoản).", False)
            return
        tried: set[str] = set()
        switched = {"value": False}

        def after_check(account: MuseAccount | None, error: str) -> None:
            if account is None:
                callback(False, error, switched["value"])
                return
            tried.add(account.id)
            now = time.time()
            # Đọc được hạn mức và còn hạn mức tuần (hoặc không đọc được nhưng vẫn đăng nhập): dùng tiếp.
            cooling = self.cooling(account.id, now)
            usable = account.enabled and not account.cookie_invalid and not cooling
            if usable and (account.status(now) == STATUS_READY or (error and account.free_percent is None)):
                if error:
                    self.log_message.emit("WARN", f"Không đọc được hạn mức Muse ({error}), vẫn gửi tiếp.")
                callback(True, "", switched["value"])
                return
            untried = [
                a for a in self.store.accounts
                if a.enabled and a.id not in tried and not a.cookie_invalid and not self.cooling(a.id, now)
            ]
            # Vòng 1: tài khoản khác còn hạn mức tuần. Vòng 2: ở lại tài khoản đang dùng nếu còn tokens, không thì tài khoản khác còn tokens.
            target = next((a for a in untried if a.weekly_available(now)), None)
            if target is None:
                if usable and account.tokens_available():
                    if self._tokens_notice != account.id:
                        self._tokens_notice = account.id
                        self.log_message.emit("WARN", f"Mọi tài khoản đã hết hạn mức tuần, dùng tokens của \"{account.name}\".")
                    callback(True, "", switched["value"])
                    return
                target = next((a for a in untried if a.tokens_available()), None)
            if target is None:
                if not self._wait_cooldown(callback, switched["value"]):
                    callback(False, self.exhausted_message(), switched["value"])
                return
            if not account.enabled:
                reason = "không chọn xoay vòng"
            elif account.cookie_invalid:
                reason = "cookie hết hiệu lực"
            else:
                reason = "tạm nghỉ" if cooling else "hết hạn mức tuần"
            self.switch_to(target.id, f"\"{account.name}\" {reason}")
            switched["value"] = True
            self.check_current(after_check)

        self.check_current(after_check)

    def exhausted_message(self) -> str:
        reset = earliest_reset(self.store.accounts)
        when = f" Sớm nhất mở lại ngày {format_day(reset)}." if reset else ""
        return f"Mọi tài khoản Muse được chọn xoay vòng đều đã hết hạn mức (tuần và tokens) hoặc hết hiệu lực cookie, dừng hàng đợi.{when}"

    def describe_usage(self, account: MuseAccount) -> str:
        parts = []
        if account.free_percent is not None:
            reset = f", đặt lại {format_day(account.free_reset_at)}" if account.free_reset_at else ""
            parts.append(f"tuần {account.free_percent}%{reset}")
        if account.tokens_percent is not None:
            note = f" ({account.tokens_note})" if account.tokens_note else ""
            parts.append(f"tokens {account.tokens_percent}%{note}")
        return " · ".join(parts) or "chưa đọc được"

    def available_count(self) -> int:
        """Số tài khoản được chọn xoay vòng còn hạn mức tuần."""
        now = time.time()
        return sum(1 for a in self.store.accounts if a.enabled and a.status(now) == STATUS_READY)

    def rotation_count(self) -> int:
        return sum(1 for a in self.store.accounts if a.enabled)
