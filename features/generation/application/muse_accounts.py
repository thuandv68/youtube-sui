"""Quản lý nhiều tài khoản Muse: mỗi tài khoản một QWebEngineProfile; đọc hạn mức và tự xoay khi hết hạn mức tuần.

Hàng đợi Muse gọi `gate()` trước mỗi tin: đọc hạn mức tài khoản đang dùng (Cài đặt Muse, không tốn hạn mức),
hết hạn mức tuần thì chuyển sang tài khoản khác còn hạn mức tuần (theo thứ tự ưu tiên); mọi tài khoản hết tuần
mới dùng tokens. Sau khi chuyển luôn đọc lại hạn mức để chắc tài khoản mới dùng được.

Chế độ Muse ×2/×3: mỗi luồng một manager, dùng chung danh sách tài khoản, profile và bảng tạm nghỉ; mỗi luồng có
trang điều khiển riêng và ô "tài khoản đang dùng" riêng trong store (`store.lane_account(lane_index)`). Khi chọn tài khoản để chuyển sang,
một luồng không bao giờ lấy tài khoản luồng khác đang dùng; trùng tài khoản thì luồng số lớn hơn nhường
(luồng 1 không nhường, luồng 2 nhường luồng 1, luồng 3 nhường luồng 1 và 2).
"""

from __future__ import annotations

import time
from typing import Callable

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtWebEngineCore import QWebEngineProfile

from infrastructure.browser.controller import BrowserController
from infrastructure.browser.cookie_import import CookieSpec, cookie_expiry, import_cookies, wipe_login
from infrastructure.browser.identity import apply_chrome_identity
from providers.muse.account_store import (
    LEGACY_PROFILE,
    STATUS_ALL_OUT,
    STATUS_READY,
    MuseAccount,
    MuseAccountStore,
    apply_usage,
    earliest_reset,
)
from providers.muse.muse_client import MUSE_NOT_LOGGED_IN, MuseClient
from providers.muse.otp_login import MuseOtpLogin

# Cookie phiên đăng nhập của Muse (Hatch); không có thì cookie dán vào không đăng nhập được.
SESSION_COOKIE = "hatch_sess"

GateCallback = Callable[[bool, str, bool], None]
# Muse trả cả batch không có video ("Không tìm thấy video", lỗi tạm khi chạy bằng tokens, thường tự hồi sau
# vài phút): tài khoản nghỉ chừng này rồi mới dùng lại; trong lúc đó dùng tài khoản khác hoặc chờ.
UNAVAILABLE_COOLDOWN_SECONDS = 8 * 60
# Muse báo hết lượt video 24 giờ: không biết giờ mở lại chính xác (cửa sổ trượt 24h), khóa tài khoản chừng này
# rồi thử lại; vẫn hết thì lại khóa tiếp.
VIDEO_LIMIT_COOLDOWN_SECONDS = 3 * 3600
# Mọi tài khoản dùng được đều đang khóa: chỉ ngồi chờ nếu tài khoản sớm nhất mở lại trong chừng này; lâu hơn
# (vd. khóa tới ngày đặt lại tuần) thì dừng hàng đợi, báo hết tài khoản.
MAX_COOLDOWN_WAIT_SECONDS = 4 * 3600
# Tự đăng nhập (email + OTP) lỗi thì không tự thử lại tài khoản đó trong chừng này (vẫn bấm tay được).
AUTO_LOGIN_RETRY_SECONDS = 30 * 60


def format_day(ts: float) -> str:
    return time.strftime("%d/%m", time.localtime(ts)) if ts else "?"


class MuseAccountManager(QObject):
    accounts_changed = Signal()
    log_message = Signal(str, str)
    # Đang chờ tài khoản hết tạm nghỉ: (lúc chạy tiếp (Unix giây), tên tài khoản sẽ dùng); (0, "") = hết chờ.
    wait_changed = Signal(float, str)

    def __init__(
        self,
        store: MuseAccountStore,
        browser: BrowserController,
        client: MuseClient,
        parent: QObject | None = None,
        *,
        lane_name: str = "",
        lane_index: int = 1,
        share_with: "MuseAccountManager | None" = None,
    ) -> None:
        super().__init__(parent)
        self.store = store
        self.browser = browser
        self.client = client
        # Tên luồng ghi trong log ("Muse 2"); "" = luồng chính, log như trước.
        self.lane_name = lane_name
        # Số thứ tự luồng (1, 2, 3): trùng tài khoản thì luồng số lớn hơn nhường; tài khoản đang dùng ghi theo số này
        # trong store (store.lane_account).
        self.lane_index = lane_index
        # Các luồng còn lại (chế độ Muse ×2/×3).
        self.peers: list[MuseAccountManager] = []
        # Luồng này đang tham gia chạy nhiều luồng (theo chế độ đang chọn); luồng không dùng thì bỏ qua khi tránh trùng.
        self.in_use: Callable[[], bool] = lambda: False
        if share_with is not None:
            # Chung profile (mỗi thư mục profile chỉ được mở bởi một QWebEngineProfile) và chung bảng tạm nghỉ.
            self._profiles = share_with._profiles
            self._cooldown = share_with._cooldown
            self._login_failed = share_with._login_failed
        else:
            # Profile tạo sẵn của tab Đăng nhập Muse chính là profile cũ (muse_profile): dùng lại, không tạo trùng.
            self._profiles: dict[str, QWebEngineProfile] = {LEGACY_PROFILE: browser.profile}
            # Tài khoản tạm nghỉ vì Muse không trả video (chỉ trong phiên chạy app): id → hết nghỉ lúc.
            self._cooldown: dict[str, float] = {}
            # Tài khoản tự đăng nhập lỗi: id → lúc lỗi (không tự thử lại ngay).
            self._login_failed: dict[str, float] = {}
        self.busy = False
        self._login: MuseOtpLogin | None = None
        # Profile tạm không lưu xuống đĩa: dùng để rời ngay profile tài khoản cũ khi danh sách bị xóa sạch.
        self._blank_profile = QWebEngineProfile(self)
        apply_chrome_identity(self._blank_profile)
        # Đã báo "dùng tokens" cho tài khoản này: không báo lại mỗi tin.
        self._tokens_notice = ""
        # Tài khoản luồng này đang ngồi chờ hết tạm nghỉ ("" = không chờ): luồng khác không chờ/nhận trùng tài khoản này.
        self._wait_account_id = ""

    @property
    def current_id(self) -> str:
        return self.store.lane_account(self.lane_index)

    @current_id.setter
    def current_id(self, account_id: str) -> None:
        self.store.set_lane_account(self.lane_index, account_id)

    def peer_account_ids(self, *, higher_only: bool = False) -> set[str]:
        """Tài khoản các luồng khác đang dùng (rỗng khi không chạy nhiều luồng).

        higher_only: chỉ các luồng ưu tiên hơn (số nhỏ hơn), tức luồng mà luồng này phải nhường khi trùng.
        Không có higher_only thì gồm cả tài khoản luồng khác đang ngồi chờ hết tạm nghỉ (đã giữ chỗ): trước đây
        mỗi luồng chỉ tránh tài khoản luồng khác đang dùng, nên cả 3 luồng cùng chờ một tài khoản, tới giờ cùng
        chuyển sang nó rồi thấy nhau trùng và cùng bỏ cuộc.
        """
        if not self.in_use():
            return set()
        ids = {
            p.current_id for p in self.peers
            if p.current_id and p.in_use() and (not higher_only or p.lane_index < self.lane_index)
        }
        if not higher_only:
            ids |= {p._wait_account_id for p in self.peers if p._wait_account_id and p.in_use()}
        return ids

    def _who(self) -> str:
        return f"[{self.lane_name}] " if self.lane_name else ""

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
        return self.store.get(self.current_id)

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
        changed = account.id != self.current_id
        if changed:
            # Đang tự đăng nhập tài khoản cũ trên trang điều khiển: dừng trước khi trang đổi sang profile khác.
            self.cancel_login()
        self.current_id = account.id
        self.store.save()
        profile = self.profile_for(account)
        self.browser.set_profile(profile)
        self.client.set_profile(profile)
        if changed:
            self.log_message.emit("INFO", f"{self._who()}Chuyển sang tài khoản Muse \"{account.name}\"{f' ({reason})' if reason else ''}.")
        self.accounts_changed.emit()
        return True

    # ---------- thêm / sửa / xóa ----------

    def find_by_email(self, email: str) -> MuseAccount | None:
        email = email.strip().lower()
        return next((a for a in self.store.accounts if email and a.email.lower() == email), None)

    def add_account(self, name: str, specs: list[CookieSpec], *, email: str = "", otp_url: str = "") -> MuseAccount:
        account = self.store.add(name)
        account.email, account.otp_url = email, otp_url
        self._write_cookies(account, specs)
        self.log_message.emit("INFO", f"Đã thêm tài khoản Muse \"{account.name}\" ({len(specs)} cookie).")
        self.accounts_changed.emit()
        self._wake_all()
        return account

    def update_cookies(self, account_id: str, specs: list[CookieSpec], *, email: str = "", otp_url: str = "") -> None:
        account = self.store.get(account_id)
        if account is None:
            return
        account.email = email or account.email
        account.otp_url = otp_url or account.otp_url
        self._write_cookies(account, specs)
        if account.id == self.current_id:
            # Trang đang mở giữ phiên cũ: tải lại để dùng cookie mới.
            self.client.reload()
        for peer in self.peers:
            if account.id == peer.current_id:
                peer.client.reload()
        self.log_message.emit("INFO", f"Đã cập nhật cookie tài khoản Muse \"{account.name}\".")
        self.accounts_changed.emit()
        self._wake_all()

    def _write_cookies(self, account: MuseAccount, specs: list[CookieSpec]) -> None:
        import_cookies(self.profile_for(account), specs, clear_existing=True)
        account.cookie_expires = cookie_expiry(specs, SESSION_COOKIE)
        account.cookie_invalid = False
        # Vừa cập nhật cookie: tài khoản dùng lại được, tick lại (có thể đã bị bỏ tick vì mất đăng nhập).
        account.enabled = True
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
            account.video_limit_until = 0.0
            account.region_blocked = False
            account.login_checkpoint = False
            account.enabled = True
            self._login_failed.pop(account.id, None)
            self._cooldown.pop(account.id, None)
            self.store.save()
            self.accounts_changed.emit()
            self._wake_all()

    def _wake_all(self) -> None:
        """Có tài khoản vừa dùng được (thêm, bật, đặt lại trạng thái, cập nhật cookie): luồng nào đang chờ tài khoản
        hết tạm nghỉ thì kiểm tra lại ngay. Trước 18/12/2026 chỉ Thêm tài khoản mới đánh thức, tick bật tài khoản
        trong lúc chạy vẫn hiện "HẾT TÀI KHOẢN" tới giờ chờ."""
        for manager in [self, *self.peers]:
            manager.wake_wait()

    def remove(self, account_id: str) -> None:
        account = self.store.get(account_id)
        if account is None:
            return
        was_current = account.id == self.current_id
        self.store.remove(account_id)
        if was_current and self.store.accounts and self.lane_index <= 1:
            self.switch_to(self.current_id, "tài khoản cũ đã xóa")
        profile = self._profiles.get(account.profile)
        if profile is not None:
            # Trang nào còn mở bằng profile này phải rời đi trước, không thì trang có thể ghi cookie trở lại.
            for manager in [self, *self.peers]:
                if manager.client.page.profile() is profile:
                    manager.cancel_login()
                    manager.client.set_profile(manager._blank_profile)
                if manager.browser.page.profile() is profile:
                    manager.browser.set_profile(manager._blank_profile)
                    manager.browser.load_url(manager.client.HOME_URL)
        wipe_login(profile, self.store.data_dir, account.profile)
        self._cooldown.pop(account.id, None)
        self._login_failed.pop(account.id, None)
        self.log_message.emit("INFO", f"Đã xóa tài khoản Muse \"{account.name}\" và cookie đăng nhập.")
        self.accounts_changed.emit()

    def remove_all(self) -> None:
        # Xóa cookie ngay khi các profile còn sống. Thư mục profile sẽ được store dọn ở lần mở app sau,
        # vì Chromium không cho xóa an toàn thư mục của profile đang mở.
        # Tài khoản chưa mở trong phiên này thì xóa luôn thư mục.
        for profile in self._profiles.values():
            profile.cookieStore().deleteAllCookies()
        for account in self.store.accounts:
            if account.profile not in self._profiles:
                wipe_login(None, self.store.data_dir, account.profile)
        count = self.store.remove_all()
        if not count:
            return
        for manager in [self, *self.peers]:
            manager.cancel_login()
            manager.browser.set_profile(manager._blank_profile)
            manager.client.set_profile(manager._blank_profile)
            manager.browser.load_url(manager.client.HOME_URL)
        self._cooldown.clear()
        self._login_failed.clear()
        self.log_message.emit(
            "INFO",
            f"Đã xóa toàn bộ {count} tài khoản Muse và thoát phiên đăng nhập trên các tab "
            "(dữ liệu profile được dọn ở lần mở app sau).",
        )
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
            if enabled:
                self._wake_all()

    def _untick(self, account: MuseAccount, why: str, *, comes_back: bool) -> None:
        """Đang tạo mà tài khoản không tạo được nữa (hết lượt, hạn chế khu vực, mất đăng nhập): bỏ tick để khỏi xoay
        vòng sang. `comes_back`: hết lượt → tới giờ đặt lại thì revive_reset_accounts tự tick lại; còn lại người dùng
        sửa xong (cập nhật cookie, Đặt lại trạng thái) thì tick lại."""
        if not account.enabled:
            return
        account.enabled = False
        self.store.save()
        after = "tự tick lại khi tới giờ đặt lại hạn mức" if comes_back else "sửa xong thì tick lại hoặc bấm Đặt lại trạng thái"
        self.log_message.emit("WARN", f"{self._who()}Tài khoản Muse \"{account.name}\" {why}: bỏ tick ({after}).")
        self.accounts_changed.emit()

    def revive_reset_accounts(self) -> list[str]:
        """Tài khoản đang bỏ tick vì đã hết lượt (hết hạn mức tuần hoặc bị khóa hết lượt video) mà đã tới giờ đặt lại:
        tự tick lại để xoay vòng dùng tiếp. Gọi lúc mở app và trước mỗi lần chọn tài khoản (gate). Trả tên các tài
        khoản vừa bật.

        Tài khoản bỏ tick khi còn hạn mức (người dùng tự loại) không bị bật lại; tài khoản bị chặn khu vực hoặc vướng
        checkpoint đăng nhập cũng không (cần người dùng xử lý tay)."""
        now = time.time()
        revived = []
        for account in self.store.accounts:
            if account.enabled or account.region_blocked or account.login_checkpoint:
                continue
            # Hết lượt mà đã qua giờ đặt lại (hạn mức tuần và khóa hết lượt video, nếu có, đều đã hết).
            if account.exhausted() and account.weekly_available(now) and account.video_limit_until <= now:
                account.enabled = True
                account.video_limit_until = 0.0
                revived.append(account.name)
        if revived:
            self.store.save()
            names = ", ".join(f'"{name}"' for name in revived)
            self.log_message.emit("INFO", f"{self._who()}Tài khoản Muse đã tới ngày đặt lại hạn mức, tự tick dùng lại: {names}.")
            self.accounts_changed.emit()
        return revived

    def spare_ready(self) -> bool:
        """Còn tài khoản được tick, sẵn sàng (còn hạn mức tuần, không tạm nghỉ, đăng nhập được) mà các luồng khác chưa
        dùng: luồng đã rút lui vì hết tài khoản chạy tiếp được."""
        now = time.time()
        peer_ids = self.peer_account_ids()
        return any(
            a.enabled and a.id not in peer_ids and not a.region_blocked and self._login_ok(a)
            and not self.cooling(a.id, now) and a.weekly_available(now)
            for a in self.store.accounts
        )

    def count_video(self) -> None:
        self.store.count_video(self.current_id)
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
            f"{self._who()}Tài khoản Muse \"{account.name}\" không trả video, tạm nghỉ tới {time.strftime('%H:%M', time.localtime(until))}.",
        )
        self.accounts_changed.emit()

    def report_video_limit(self, weekly: bool = False) -> None:
        """Muse báo tài khoản đang dùng hết lượt video: khóa tài khoản (lưu lại), batch sau dùng tài khoản khác.

        `weekly`: hết lượt theo tuần → khóa tới ngày đặt lại hạn mức tuần (đọc từ Cài đặt), không rõ thì 24 giờ;
        còn lại (24 giờ) khóa VIDEO_LIMIT_COOLDOWN_SECONDS rồi thử lại.
        """
        account = self.current()
        if account is None:
            return
        now = time.time()
        if weekly:
            reset = account.free_reset_at if account.free_reset_at > now + 3600 else 0.0
            account.video_limit_until = reset or now + 24 * 3600
            kind = "hết lượt video tuần"
        else:
            account.video_limit_until = now + VIDEO_LIMIT_COOLDOWN_SECONDS
            kind = "hết lượt video 24 giờ"
        self.store.save()
        self._untick(account, kind, comes_back=True)
        until = time.strftime("%H:%M %d/%m", time.localtime(account.video_limit_until))
        self.log_message.emit("WARN", f"{self._who()}Tài khoản Muse \"{account.name}\" {kind}, không dùng tới {until}.")
        self.accounts_changed.emit()

    def report_region_blocked(self) -> None:
        """Muse báo tạo video không khả dụng ở quốc gia/khu vực của tài khoản: khóa hẳn (lưu lại), dùng tài khoản khác."""
        account = self.current()
        if account is None:
            return
        account.region_blocked = True
        self.store.save()
        self._untick(account, "bị hạn chế khu vực", comes_back=False)
        self.log_message.emit(
            "WARN",
            f"{self._who()}Tài khoản Muse \"{account.name}\" bị hạn chế tạo video theo quốc gia/khu vực: bỏ khỏi xoay vòng "
            "(bấm đặt lại trạng thái tài khoản để dùng lại).",
        )
        self.accounts_changed.emit()

    def cool_until(self, account_id: str) -> float:
        """Thời điểm tài khoản dùng lại được: tạm nghỉ trong phiên hoặc khóa vì hết lượt video 24 giờ.

        Tài khoản bị chặn theo khu vực: vô hạn (không bao giờ hết nghỉ, không chờ nó).
        """
        account = self.store.get(account_id)
        if account is not None and getattr(account, "region_blocked", False):
            return float("inf")
        limit = getattr(account, "video_limit_until", 0.0) if account is not None else 0.0
        return max(self._cooldown.get(account_id, 0.0), limit)

    def cooling(self, account_id: str, now: float | None = None) -> bool:
        return self.cool_until(account_id) > (now if now is not None else time.time())

    def _wait_cooldown(self, callback: GateCallback, switched: bool) -> bool:
        """Còn tài khoản chỉ vướng tạm nghỉ: chờ tới lúc hết nghỉ sớm nhất rồi kiểm tra lại. False = không có."""
        now = time.time()
        peer_ids = self.peer_account_ids()
        waiting = [
            (self.cool_until(a.id), a) for a in self.store.accounts
            if a.enabled and a.id not in peer_ids and self.cooling(a.id, now) and self._login_ok(a) and not a.region_blocked
            and (a.weekly_available(now) or a.tokens_available())
        ]
        if not waiting:
            return False
        until, account = min(waiting, key=lambda item: item[0])
        if until - now > MAX_COOLDOWN_WAIT_SECONDS:
            return False
        self.log_message.emit(
            "WARN",
            f"{self._who()}Mọi tài khoản Muse dùng được đang tạm nghỉ, chờ tới {time.strftime('%H:%M', time.localtime(until))} "
            f"rồi tạo tiếp bằng \"{account.name}\".",
        )

        def resume() -> None:
            self._wait_timer = None
            # Thôi giữ chỗ: từ giờ tài khoản là tài khoản đang dùng của luồng này (luồng khác tránh qua current_id).
            self._wait_account_id = ""
            self.wait_changed.emit(0.0, "")
            if self.current() is None or self.current().id != account.id:
                self.switch_to(account.id, "hết tạm nghỉ")
            self.gate(lambda ok, message, changed: callback(ok, message, True))

        self.cancel_wait()
        timer = QTimer(self)
        timer.setSingleShot(True)
        timer.timeout.connect(resume)
        timer.start(int(max(1.0, until - now + 1) * 1000))
        self._wait_timer = timer
        self._wait_account_id = account.id
        self.wait_changed.emit(until, account.name)
        return True

    def wake_wait(self) -> None:
        """Đang chờ tài khoản hết tạm nghỉ mà có tài khoản mới (vừa thêm): kiểm tra lại ngay thay vì chờ tới giờ."""
        timer = getattr(self, "_wait_timer", None)
        if timer is not None:
            self.log_message.emit("INFO", f"{self._who()}Có tài khoản Muse mới, thôi chờ, kiểm tra tài khoản để tạo tiếp ngay.")
            timer.start(500)

    def cancel_wait(self) -> None:
        """Huỷ lượt chờ tài khoản hết tạm nghỉ (Dừng, hoặc gate mới thay thế): không tự đổi tài khoản về sau."""
        timer = getattr(self, "_wait_timer", None)
        self._wait_timer = None
        self._wait_account_id = ""
        if timer is not None:
            timer.stop()
            timer.deleteLater()
            self.wait_changed.emit(0.0, "")

    # ---------- hạn mức ----------

    def check_current(self, callback: Callable[[MuseAccount | None, str], None], *, auto_login: bool = True) -> None:
        """Đọc hạn mức tài khoản đang dùng và ghi lại; callback(account, lỗi).

        Chưa đăng nhập (cookie hết hạn) mà tài khoản có email + link OTP: tự đăng nhập lại rồi đọc lại hạn mức.
        """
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
                    if auto_login and self.can_auto_login(account) and self.current_id == account.id:
                        self.log_message.emit("WARN", f"{self._who()}Tài khoản Muse \"{account.name}\" hết phiên đăng nhập, tự đăng nhập lại bằng email + OTP...")
                        self.login_with_otp(lambda ok, _err: self.check_current(callback, auto_login=False))
                        return
                    account.cookie_invalid = True
                    self.store.save()
                    self.log_message.emit("WARN", f"{self._who()}Tài khoản Muse \"{account.name}\" chưa đăng nhập (cookie hết hiệu lực?).")
                self.accounts_changed.emit()
                callback(account, error)
                return
            account.cookie_invalid = False
            apply_usage(account, rows, time.time())
            self.store.save()
            self.log_message.emit("INFO", f"{self._who()}Hạn mức Muse \"{account.name}\": {self.describe_usage(account)}.")
            self.accounts_changed.emit()
            callback(account, "")

        self.client.read_usage(on_usage)

    # ---------- tự đăng nhập email + OTP ----------

    def can_auto_login(self, account: MuseAccount, *, manual: bool = False) -> bool:
        if not (account.email and account.otp_url):
            return False
        if account.login_checkpoint and not manual:
            return False
        failed = self._login_failed.get(account.id, 0.0)
        return manual or time.time() - failed > AUTO_LOGIN_RETRY_SECONDS

    def _login_ok(self, account: MuseAccount) -> bool:
        """Dùng được về mặt đăng nhập: cookie còn hiệu lực, hoặc hết hiệu lực nhưng tự đăng nhập lại được (có email +
        link OTP, không vừa thử hỏng trong AUTO_LOGIN_RETRY_SECONDS)."""
        return not account.cookie_invalid or self.can_auto_login(account)

    @property
    def logging_in(self) -> bool:
        return self._login is not None

    def login_with_otp(self, done: Callable[[bool, str], None], *, fresh: bool = False) -> None:
        """Đăng nhập tài khoản đang dùng bằng email + mã OTP đọc từ link đã lưu; done(ok, lỗi).

        `fresh=True` (bấm tay "Đăng nhập lại"): xóa phiên cũ trong profile trước, luôn đăng nhập mới.
        """
        account = self.current()
        if account is None or not (account.email and account.otp_url):
            done(False, "Tài khoản chưa có email + link OTP")
            return
        if self._login is not None:
            done(False, "Đang tự đăng nhập")
            return

        def finished(ok: bool, error: str) -> None:
            cancelled = self._login is not None and self._login.cancelled
            checkpoint = self._login is not None and self._login.checkpoint
            self._login = None
            if cancelled:
                self.client.diag.emit(f"[{account.name}] hủy tự đăng nhập (đổi tài khoản)")
            elif ok:
                self._login_failed.pop(account.id, None)
                account.cookie_invalid = False
                account.login_checkpoint = False
                account.cookie_expires = 0.0
                self.store.save()
                self.log_message.emit("SUCCESS", f"{self._who()}Đã tự đăng nhập lại tài khoản Muse \"{account.name}\".")
                # Trang điều khiển đang ở trạng thái "chưa đăng nhập": mở lại từ đầu với phiên mới.
                self.client.reload()
            else:
                self._login_failed[account.id] = time.time()
                account.cookie_invalid = True
                account.login_checkpoint = checkpoint
                self.store.save()
                self.log_message.emit("WARN", f"{self._who()}Tự đăng nhập tài khoản Muse \"{account.name}\" không được: {error}")
            self.accounts_changed.emit()
            done(ok, error)

        if fresh:
            self.profile_for(account).cookieStore().deleteAllCookies()
        self._login = MuseOtpLogin(
            self.client, account.email, account.otp_url, finished,
            lambda text: self.client.diag.emit(f"[{account.name}] {text}"),
        )
        self._login.start()

    def cancel_login(self) -> None:
        if self._login is not None:
            self._login.cancel()

    def refresh_after_run(self) -> None:
        """Hàng đợi Muse vừa dừng: đọc lại hạn mức/token tài khoản đang dùng (batch cuối chưa được trừ trên bảng).

        Trong lúc tạo, gate() đã đọc trước mỗi tin nên bảng cập nhật theo từng batch.
        """
        if self.busy or self.current() is None:
            return
        self.check_current(lambda account, error: None)

    def check_all(self, done: Callable[[], None] | None = None, ids: list[str] | None = None) -> None:
        """Lần lượt mở từng tài khoản đọc hạn mức, xong quay về tài khoản ban đầu.

        `ids`: chỉ kiểm tra các tài khoản này (vd. vừa Thêm nhanh); None = mọi tài khoản.
        """
        if self.busy:
            return
        self.busy = True
        start_id = self.current_id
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

    @staticmethod
    def check_parallel(
        managers: "list[MuseAccountManager]", ids: list[str], done: Callable[[], None] | None = None
    ) -> None:
        """Kiểm tra hạn mức `ids` bằng nhiều luồng cùng lúc (mỗi luồng một trang Muse riêng), chỉ dùng khi không tạo video.

        Các luồng lấy chung một hàng đợi nên mỗi tài khoản chỉ một luồng mở; xong luồng nào quay về tài khoản ban đầu
        của luồng đó. ~40 tài khoản: ~5 phút một luồng → <2 phút ba luồng.
        """
        workers = [m for m in managers if not m.busy]
        if not workers:
            return
        store = workers[0].store
        queue = [i for i in ids if store.get(i) is not None]
        left = {"n": len(workers)}

        def finish(manager: "MuseAccountManager", start_id: str) -> None:
            if start_id and store.get(start_id) is not None and manager.current_id != start_id:
                manager.switch_to(start_id)
            manager.busy = False
            left["n"] -= 1
            if left["n"] == 0:
                workers[0].accounts_changed.emit()
                if done:
                    done()

        def step(manager: "MuseAccountManager", start_id: str) -> None:
            while queue and store.get(queue[0]) is None:
                queue.pop(0)
            if not queue:
                finish(manager, start_id)
                return
            manager.switch_to(queue.pop(0))
            manager.check_current(lambda account, error: step(manager, start_id))

        for manager in workers:
            manager.busy = True
        for manager in workers:
            step(manager, manager.current_id)

    def assign_idle(self) -> None:
        """Lúc không tạo video: luồng 2/3 chưa có tài khoản hoặc trùng tài khoản luồng ưu tiên hơn → nhận sẵn tài khoản
        khác, để tab Muse 2/3 mở được ngay (không chờ tới lúc bấm Bắt đầu tạo)."""
        if self.lane_index <= 1 or not self.peers:
            return
        # Luồng ưu tiên hơn luôn được tránh; luồng sau chỉ tránh khi đang dùng (vd. chế độ ×3).
        higher = {p.current_id for p in self.peers if p.current_id and p.lane_index < self.lane_index}
        lower = {p.current_id for p in self.peers if p.current_id and p.lane_index > self.lane_index and p.in_use()}
        self._claim_own_account(higher, higher | lower)

    def _claim_own_account(self, yield_to: set[str] | None = None, avoid: set[str] | None = None) -> bool | None:
        """Luồng 2/3 chưa có tài khoản hoặc đang trùng tài khoản luồng ưu tiên hơn: nhận tài khoản khác
        (ưu tiên còn hạn mức tuần), không lấy tài khoản luồng khác đang dùng.

        Trả True nếu vừa đổi tài khoản, False nếu không cần đổi, None nếu không còn tài khoản nào khác.
        Luồng 1 luôn giữ tài khoản đang chọn (luồng số lớn hơn là bên nhường).
        """
        if self.lane_index <= 1:
            return False
        if yield_to is None:
            yield_to = self.peer_account_ids(higher_only=True)
        if avoid is None:
            avoid = self.peer_account_ids()
        current = self.current()
        if current is not None and current.id not in yield_to:
            return False
        now = time.time()
        others = [a for a in self.store.accounts if a.id not in avoid]
        fresh = [a for a in others if a.enabled and self._login_ok(a) and not self.cooling(a.id, now)]
        target = (
            next((a for a in fresh if a.weekly_available(now)), None)
            or next((a for a in fresh if a.tokens_available()), None)
            or next((a for a in others if a.enabled and self._login_ok(a) and not a.region_blocked), None)
        )
        if target is None:
            return None
        self.switch_to(target.id, "trùng tài khoản luồng khác" if current is not None else f"luồng {self.lane_index} nhận tài khoản")
        return True

    def gate(self, callback: GateCallback) -> None:
        """Trước mỗi tin: callback(ok, thông báo, đã đổi tài khoản). Hết sạch hạn mức thì ok=False."""
        self.cancel_wait()
        if not self.store.accounts:
            callback(True, "", False)
            return
        self.revive_reset_accounts()
        claimed = self._claim_own_account()
        if claimed is None:
            lanes = 1 + sum(1 for p in self.peers if p.in_use())
            callback(False, f"{self._who()}Không còn tài khoản Muse nào khác cho luồng này (Muse ×{lanes} cần ít nhất {lanes} tài khoản).", False)
            return
        if not self.store.auto_rotate:
            current = self.current()
            if current is not None and current.region_blocked:
                callback(
                    False,
                    f"{self._who()}Tài khoản Muse \"{current.name}\" bị hạn chế tạo video theo quốc gia/khu vực. "
                    "Bật tự xoay vòng hoặc chọn tài khoản khác.",
                    False,
                )
                return
            if current is not None and self.cooling(current.id):
                until = self.cool_until(current.id)
                self.log_message.emit("WARN", f"{self._who()}Tài khoản Muse \"{current.name}\" đang tạm nghỉ, chờ tới {time.strftime('%H:%M', time.localtime(until))}.")
                QTimer.singleShot(int(max(1.0, until - time.time() + 1) * 1000), lambda: callback(True, "", True))
                return
            callback(True, "", claimed)
            return
        if not any(a.enabled for a in self.store.accounts):
            if any(a.exhausted() for a in self.store.accounts):
                callback(False, self.exhausted_message(), False)
                return
            callback(False, "Chưa chọn tài khoản Muse nào để xoay vòng (tick ô ở cột # trong danh sách tài khoản).", False)
            return
        tried: set[str] = set()
        switched = {"value": bool(claimed)}

        def after_check(account: MuseAccount | None, error: str) -> None:
            if account is None:
                callback(False, error, switched["value"])
                return
            tried.add(account.id)
            now = time.time()
            if account.status(now) == STATUS_ALL_OUT:
                self._untick(account, "hết hạn mức tuần và tokens", comes_back=True)
            elif account.cookie_invalid and not self._login_ok(account):
                self._untick(account, "mất đăng nhập, không tự đăng nhập lại được", comes_back=False)
            peer_ids = self.peer_account_ids()
            # Đọc được hạn mức và còn hạn mức tuần (hoặc không đọc được nhưng vẫn đăng nhập): dùng tiếp.
            cooling = self.cooling(account.id, now)
            usable = account.enabled and not account.cookie_invalid and not cooling and account.id not in peer_ids
            if usable and (account.status(now) == STATUS_READY or (error and account.free_percent is None)):
                if error:
                    self.log_message.emit("WARN", f"Không đọc được hạn mức Muse ({error}), vẫn gửi tiếp.")
                callback(True, "", switched["value"])
                return
            untried = [
                a for a in self.store.accounts
                if a.enabled and a.id not in tried and a.id not in peer_ids and self._login_ok(a) and not self.cooling(a.id, now)
            ]
            # Tài khoản lỗi cookie (chờ tự đăng nhập lại) xếp sau các tài khoản đang đăng nhập được.
            untried.sort(key=lambda a: a.cookie_invalid)
            # Vòng 1: tài khoản khác còn hạn mức tuần. Vòng 2: ở lại tài khoản đang dùng nếu còn tokens, không thì tài khoản khác còn tokens.
            target = next((a for a in untried if a.weekly_available(now)), None)
            if target is None:
                if usable and account.tokens_available():
                    if self._tokens_notice != account.id:
                        self._tokens_notice = account.id
                        self.log_message.emit("WARN", f"{self._who()}Mọi tài khoản đã hết hạn mức tuần, dùng tokens của \"{account.name}\".")
                    callback(True, "", switched["value"])
                    return
                target = next((a for a in untried if a.tokens_available()), None)
            if target is None:
                if not self._wait_cooldown(callback, switched["value"]):
                    callback(False, self.exhausted_message(), switched["value"])
                return
            if account.id in peer_ids:
                reason = "luồng khác đang dùng"
            elif account.status(now) == STATUS_ALL_OUT:
                reason = "hết hạn mức tuần và tokens"
            elif account.cookie_invalid:
                reason = "cookie hết hiệu lực"
            elif account.region_blocked:
                reason = "bị hạn chế khu vực"
            elif not account.enabled:
                reason = "không chọn xoay vòng"
            else:
                reason = "tạm nghỉ" if cooling else "hết hạn mức tuần"
            self.switch_to(target.id, f"\"{account.name}\" {reason}")
            switched["value"] = True
            self.check_current(after_check)

        self.check_current(after_check)

    def exhausted_message(self) -> str:
        reset = earliest_reset(self.store.accounts)
        when = f" Sớm nhất mở lại ngày {format_day(reset)}." if reset else ""
        return f"{self._who()}Mọi tài khoản Muse được chọn xoay vòng đều đã hết hạn mức (tuần và tokens), hết hiệu lực cookie hoặc bị hạn chế khu vực, dừng hàng đợi.{when}"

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
        return sum(1 for a in self.store.accounts if a.enabled and not a.region_blocked and a.status(now) == STATUS_READY)

    def rotation_count(self) -> int:
        return sum(1 for a in self.store.accounts if a.enabled)
