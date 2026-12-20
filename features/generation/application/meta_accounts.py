"""Quản lý nhiều tài khoản Meta AI: mỗi tài khoản một QWebEngineProfile; xoay vòng khi Meta báo hết quota.

Hàng đợi Meta gọi `gate()` trước mỗi tin: tài khoản đang dùng còn dùng được (chưa bị báo hết quota trong
khoảng nghỉ, chưa chạm trần/ngày, cookie còn hiệu lực) thì gửi tiếp; không thì chuyển sang tài khoản kế tiếp
theo thứ tự ưu tiên và kiểm tra đăng nhập trước khi gửi. Hết quota chỉ biết qua câu trả lời: runner gọi
`report_quota()`.
"""

from __future__ import annotations

import time
from typing import Callable

from PySide6.QtCore import QObject, Signal
from PySide6.QtWebEngineCore import QWebEngineProfile

from features.generation.domain.meta_ai import META_DAILY_CAP, META_QUOTA_COOLDOWN_HOURS
from infrastructure.browser.controller import BrowserController
from infrastructure.browser.cookie_import import CookieSpec, cookie_expiry, import_cookies
from infrastructure.browser.identity import apply_chrome_identity
from providers.meta_ai.account_store import MetaAccount, MetaAccountStore, earliest_reopen, today_key
from providers.meta_ai.meta_client import MetaClient
from providers.muse.muse_client import MUSE_NOT_LOGGED_IN

# Cookie phiên đăng nhập của meta.ai (httpOnly, không đọc được bằng JS nên chưa kiểm chứng tên chắc chắn).
SESSION_COOKIES = ("ecto_1_sess", "abra_sess")

GateCallback = Callable[[bool, str, bool], None]


def format_time(ts: float) -> str:
    if not ts:
        return "?"
    same_day = time.strftime("%Y%m%d", time.localtime(ts)) == time.strftime("%Y%m%d")
    return time.strftime("%H:%M" if same_day else "%H:%M %d/%m", time.localtime(ts))


class MetaAccountManager(QObject):
    accounts_changed = Signal()
    log_message = Signal(str, str)

    def __init__(self, store: MetaAccountStore, browser: BrowserController, client: MetaClient, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.store = store
        self.browser = browser
        self.client = client
        self._default_profile = browser.profile
        self._profiles: dict[str, QWebEngineProfile] = {}
        self.busy = False

    # ---------- profile / chuyển tài khoản ----------

    def profile_for(self, account: MetaAccount) -> QWebEngineProfile:
        profile = self._profiles.get(account.profile)
        if profile is None:
            path = self.store.profile_dir(account)
            profile = QWebEngineProfile(f"FootageFinderMeta_{account.id}", self)
            profile.setPersistentStoragePath(str(path))
            profile.setCachePath(str(path / "cache"))
            profile.setPersistentCookiesPolicy(QWebEngineProfile.PersistentCookiesPolicy.ForcePersistentCookies)
            apply_chrome_identity(profile)
            self._profiles[account.profile] = profile
        return profile

    def current(self) -> MetaAccount | None:
        return self.store.current()

    def activate_current(self) -> None:
        """Lúc mở app: trang Meta dùng profile của tài khoản đang chọn (chưa có tài khoản: profile mặc định)."""
        account = self.current()
        profile = self.profile_for(account) if account is not None else self._default_profile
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
            self.log_message.emit("INFO", f"Chuyển sang tài khoản Meta AI \"{account.name}\"{f' ({reason})' if reason else ''}.")
        self.accounts_changed.emit()
        return True

    # ---------- thêm / sửa / xóa ----------

    def add_account(self, name: str, specs: list[CookieSpec]) -> MetaAccount:
        account = self.store.add(name)
        self._write_cookies(account, specs)
        self.log_message.emit("INFO", f"Đã thêm tài khoản Meta AI \"{account.name}\" ({len(specs)} cookie).")
        if len(self.store.accounts) == 1:
            # Tài khoản đầu tiên thay profile mặc định.
            self.switch_to(account.id)
        self.accounts_changed.emit()
        return account

    def update_cookies(self, account_id: str, specs: list[CookieSpec]) -> None:
        account = self.store.get(account_id)
        if account is None:
            return
        self._write_cookies(account, specs)
        if account.id == self.store.current_id:
            self.client.reload()
        self.log_message.emit("INFO", f"Đã cập nhật cookie tài khoản Meta AI \"{account.name}\".")
        self.accounts_changed.emit()

    def _write_cookies(self, account: MetaAccount, specs: list[CookieSpec]) -> None:
        import_cookies(self.profile_for(account), specs, clear_existing=True)
        account.cookie_expires = next((cookie_expiry(specs, n) for n in SESSION_COOKIES if cookie_expiry(specs, n)), 0.0)
        account.cookie_invalid = False
        self.store.save()

    def rename(self, account_id: str, name: str) -> None:
        account = self.store.get(account_id)
        if account is not None and name.strip():
            account.name = name.strip()
            self.store.save()
            self.accounts_changed.emit()

    def reset_status(self, account_id: str) -> None:
        """Quên trạng thái hết quota/lỗi cookie: lần chạy sau thử lại tài khoản này ngay."""
        account = self.store.get(account_id)
        if account is not None:
            account.quota_until = 0.0
            account.cookie_invalid = False
            self.store.save()
            self.accounts_changed.emit()

    def remove(self, account_id: str) -> None:
        account = self.store.get(account_id)
        if account is None:
            return
        was_current = account.id == self.store.current_id
        self.store.remove(account_id)
        if was_current:
            if self.current() is not None:
                self.switch_to(self.store.current_id, "tài khoản cũ đã xóa")
            else:
                self.activate_current()
        self.log_message.emit("INFO", f"Đã xóa tài khoản Meta AI \"{account.name}\" (dữ liệu đăng nhập xóa ở lần mở app sau).")
        self.accounts_changed.emit()

    def reorder(self, ids: list[str]) -> None:
        self.store.reorder(ids)
        self.accounts_changed.emit()

    def set_auto_rotate(self, enabled: bool) -> None:
        self.store.auto_rotate = enabled
        self.store.save()

    def count_video(self) -> None:
        if self.store.current_id:
            self.store.count_video(self.store.current_id)
            self.accounts_changed.emit()

    def report_quota(self) -> None:
        """Meta báo hết quota trong câu trả lời: tài khoản đang dùng nghỉ một khoảng rồi mới dùng lại."""
        account = self.store.mark_quota(self.store.current_id) if self.store.current_id else None
        if account is None:
            self.log_message.emit("WARN", "Meta AI báo hết quota tạo video (chưa thêm tài khoản nào để xoay vòng).")
            return
        self.log_message.emit(
            "WARN",
            f"Tài khoản Meta AI \"{account.name}\" hết quota sau {account.last_quota_videos} video, "
            f"nghỉ tới {format_time(account.quota_until)}.",
        )
        self.accounts_changed.emit()

    # ---------- đăng nhập ----------

    def check_current(self, callback: Callable[[MetaAccount | None, str], None]) -> None:
        """Mở Meta bằng tài khoản đang dùng, ghi lại cookie còn hiệu lực hay không; callback(account, lỗi)."""
        account = self.current()

        def on_ready(ok: bool, message: str) -> None:
            if account is None or self.store.get(account.id) is None:
                callback(account, "" if ok else message)
                return
            if ok:
                account.cookie_invalid = False
            elif self.client.state == MUSE_NOT_LOGGED_IN:
                account.cookie_invalid = True
                self.log_message.emit("WARN", f"Tài khoản Meta AI \"{account.name}\" chưa đăng nhập (cookie hết hiệu lực?).")
            self.store.save()
            self.accounts_changed.emit()
            callback(account, "" if ok else message)

        self.client.ensure_ready(on_ready)

    def check_all(self, done: Callable[[], None] | None = None, ids: list[str] | None = None) -> None:
        """Lần lượt mở từng tài khoản kiểm tra đăng nhập, xong quay về tài khoản ban đầu (`ids`: chỉ các tài khoản này)."""
        if self.busy:
            return
        self.busy = True
        start_id = self.store.current_id
        queue = [a.id for a in self.store.accounts if ids is None or a.id in ids]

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

    # ---------- trước mỗi tin ----------

    def gate(self, callback: GateCallback) -> None:
        """callback(ok, thông báo, đã đổi tài khoản). Không còn tài khoản nào dùng được thì ok=False."""
        if not self.store.accounts:
            callback(True, "", False)
            return
        now = time.time()
        current = self.current()
        if current is not None and current.available(now):
            callback(True, "", False)
            return
        if not self.store.auto_rotate:
            reason = self.describe(current, now) if current is not None else "chưa chọn tài khoản"
            callback(False, f"Tài khoản Meta AI đang dùng không dùng được ({reason}) và đang tắt tự chuyển tài khoản.", False)
            return
        tried: set[str] = set()

        def try_next(reason: str) -> None:
            now_ = time.time()
            order = self.store.accounts
            start = next((i for i, a in enumerate(order) if a.id == self.store.current_id), -1)
            rotated = order[start + 1:] + order[: start + 1]
            target = next((a for a in rotated if a.id not in tried and a.available(now_)), None)
            if target is None:
                callback(False, self.exhausted_message(), bool(tried))
                return
            tried.add(target.id)
            self.switch_to(target.id, reason)

            def after_check(account: MetaAccount | None, error: str) -> None:
                if account is not None and account.cookie_invalid:
                    try_next(f"\"{account.name}\" cookie hết hiệu lực")
                    return
                if error:
                    self.log_message.emit("WARN", f"Chưa xác nhận được đăng nhập Meta AI ({error}), vẫn thử gửi.")
                callback(True, "", True)

            self.check_current(after_check)

        try_next(f"\"{current.name}\" {self.describe(current, now)}" if current is not None else "")

    def exhausted_message(self) -> str:
        reopen = earliest_reopen(self.store.accounts, time.time())
        when = f" Sớm nhất dùng lại lúc {format_time(reopen)}." if reopen else ""
        return f"Mọi tài khoản Meta AI đều đang hết quota, chạm trần {META_DAILY_CAP} video/ngày hoặc hết hiệu lực cookie.{when}"

    def describe(self, account: MetaAccount, now: float | None = None) -> str:
        now = now or time.time()
        status = account.status(now)
        if status == "invalid":
            return "cookie hết hiệu lực"
        if status == "quota":
            return f"hết quota, nghỉ tới {format_time(account.quota_until)}"
        if status == "daily_cap":
            return f"đủ {META_DAILY_CAP} video hôm nay"
        return "sẵn sàng"

    def available_count(self) -> int:
        now = time.time()
        return sum(1 for a in self.store.accounts if a.available(now))

    def videos_today(self, account: MetaAccount) -> int:
        return account.videos_on(today_key())

    @staticmethod
    def cooldown_hours() -> int:
        return META_QUOTA_COOLDOWN_HOURS
