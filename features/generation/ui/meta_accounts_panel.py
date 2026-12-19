"""Danh sách tài khoản Meta AI ở tab Đăng nhập Meta AI: thêm bằng cookie, kéo thả đổi thứ tự ưu tiên, xem quota.

Meta không có trang hạn mức: trạng thái là "hết quota" do Meta báo trong câu trả lời (nghỉ vài giờ rồi thử lại),
số video hôm nay và lần hết quota gần nhất tạo được bao nhiêu video.
"""

from __future__ import annotations

import time

from features.generation.application.meta_accounts import SESSION_COOKIES, MetaAccountManager, format_time
from features.generation.domain.meta_ai import META_DAILY_CAP, META_QUOTA_COOLDOWN_HOURS
from features.generation.ui.muse_accounts_panel import MuseAccountsPanel
from providers.meta_ai.account_store import STATUS_DAILY_CAP, STATUS_INVALID, STATUS_QUOTA, MetaAccount

_ACTIVE_COLOR = "#60a5fa"
_READY_COLOR = "#4ade80"
_STATUS_COLOR = {STATUS_QUOTA: "#facc15", STATUS_DAILY_CAP: "#f97316", STATUS_INVALID: "#f87171"}


class MetaAccountsPanel(MuseAccountsPanel):
    PROVIDER = "Meta AI"
    COOKIE_DOMAIN = ".meta.ai"
    SESSION_COOKIE = SESSION_COOKIES
    # Tên cookie phiên meta.ai chưa kiểm chứng (httpOnly): thiếu thì chỉ cảnh báo, kiểm tra đăng nhập sau khi lưu.
    REQUIRE_SESSION = False
    AUTO_LABEL = "Tự chuyển khi hết quota"
    AUTO_TIP = (
        f"Meta báo hết quota thì tài khoản nghỉ {META_QUOTA_COOLDOWN_HOURS} giờ, chuyển sang tài khoản kế tiếp. "
        f"Mỗi tài khoản tối đa {META_DAILY_CAP} video/ngày."
    )
    CHECK_LABEL = "Kiểm tra đăng nhập"
    ROTATION_PICK = False
    QUICK_ADD = False
    BULK_REMOVE = False

    manager: MetaAccountManager

    def _summary(self, total: int) -> str:
        return f"{self.manager.available_count()}/{total} dùng được" if total else "chưa có tài khoản"

    def _status(self, account: MetaAccount, active: bool, now: float) -> tuple[str, str]:
        status = account.status(now)
        if status == STATUS_INVALID:
            return "Cookie hết hiệu lực", _STATUS_COLOR[status]
        if status == STATUS_QUOTA:
            return f"Hết quota · thử lại {format_time(account.quota_until)}", _STATUS_COLOR[status]
        if status == STATUS_DAILY_CAP:
            return f"Đủ {META_DAILY_CAP} video hôm nay", _STATUS_COLOR[status]
        return ("Đang dùng", _ACTIVE_COLOR) if active else ("Sẵn sàng", _READY_COLOR)

    def _tooltip(self, account: MetaAccount) -> str:
        lines = [f"Từ lần hết quota gần nhất: {account.videos_since_quota} video"]
        if account.last_quota_at:
            when = time.strftime("%H:%M %d/%m", time.localtime(account.last_quota_at))
            lines.append(f"Hết quota lần gần nhất: {when}, sau {account.last_quota_videos} video ({account.quota_hits} lần)")
        return "\n".join(lines)
