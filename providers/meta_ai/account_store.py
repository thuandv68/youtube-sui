"""Danh sách tài khoản Meta AI (mỗi tài khoản một profile trình duyệt) và quy tắc chọn tài khoản khi xoay vòng.

Meta không có trang hạn mức (kiểm chứng 2026-10-15): chỉ biết hết quota khi câu trả lời ghi
"quota video tạm hết" (tool: "Media generation quota exhausted for this request."), không có giờ mở lại.
Một tài khoản free hết quota sau ~10 video. Quy tắc:
- dùng tài khoản đang chọn cho tới khi Meta báo hết quota hoặc chạm trần video/ngày;
- hết quota thì nghỉ META_QUOTA_COOLDOWN_HOURS rồi mới thử lại (Meta không báo giờ mở lại);
- đổi sang tài khoản kế tiếp còn dùng được theo thứ tự ưu tiên.

Cookie không lưu ở đây mà trong profile của từng tài khoản.
"""

from __future__ import annotations

import json
import shutil
import time
import uuid
from dataclasses import asdict, dataclass, fields
from pathlib import Path

from features.generation.domain.meta_ai import META_DAILY_CAP, META_QUOTA_COOLDOWN_HOURS

ACCOUNTS_FILE_NAME = "meta_accounts.json"
PROFILES_DIR = "meta_profiles"

STATUS_READY = "ready"
STATUS_QUOTA = "quota"
STATUS_DAILY_CAP = "daily_cap"
STATUS_INVALID = "invalid"


def today_key(now: float | None = None) -> str:
    return time.strftime("%Y-%m-%d", time.localtime(now or time.time()))


@dataclass
class MetaAccount:
    id: str
    name: str
    profile: str
    # Meta báo hết quota: không dùng tài khoản này tới thời điểm này.
    quota_until: float = 0.0
    quota_hits: int = 0
    last_quota_at: float = 0.0
    # Số video tạo được từ lần hết quota gần nhất tới lần hết quota kế tiếp (ước lượng hạn mức thật).
    videos_since_quota: int = 0
    last_quota_videos: int = 0
    # Meta báo chưa đăng nhập khi mở bằng profile này: cookie hết hiệu lực, phải cập nhật.
    cookie_invalid: bool = False
    cookie_expires: float = 0.0
    videos_day: str = ""
    videos_today: int = 0

    def videos_on(self, day: str) -> int:
        return self.videos_today if self.videos_day == day else 0

    def status(self, now: float) -> str:
        if self.cookie_invalid:
            return STATUS_INVALID
        if self.quota_until and now < self.quota_until:
            return STATUS_QUOTA
        if self.videos_on(today_key(now)) >= META_DAILY_CAP:
            return STATUS_DAILY_CAP
        return STATUS_READY

    def available(self, now: float) -> bool:
        return self.status(now) == STATUS_READY

    def reopen_at(self, now: float) -> float:
        """Khi nào dùng lại được (0 = đang dùng được hoặc phải cập nhật cookie)."""
        status = self.status(now)
        if status == STATUS_QUOTA:
            return self.quota_until
        if status == STATUS_DAILY_CAP:
            tomorrow = time.mktime(time.strptime(today_key(now), "%Y-%m-%d")) + 24 * 3600
            return tomorrow
        return 0.0


def earliest_reopen(accounts: list[MetaAccount], now: float) -> float:
    times = [a.reopen_at(now) for a in accounts if not a.cookie_invalid]
    times = [t for t in times if t]
    return min(times) if times else 0.0


class MetaAccountStore:
    """Đọc/ghi `data/meta_accounts.json`; thứ tự trong danh sách là thứ tự ưu tiên."""

    def __init__(self, data_dir: Path) -> None:
        self.data_dir = data_dir
        self.path = data_dir / ACCOUNTS_FILE_NAME
        self.accounts: list[MetaAccount] = []
        self.current_id = ""
        self.auto_rotate = True
        self.trash: list[str] = []
        self.load()

    def load(self) -> None:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            raw = {}
        known = {f.name for f in fields(MetaAccount)}
        self.accounts = [
            MetaAccount(**{k: v for k, v in item.items() if k in known})
            for item in raw.get("accounts") or []
            if isinstance(item, dict) and item.get("id") and item.get("profile")
        ]
        self.current_id = str(raw.get("current_id") or "")
        self.auto_rotate = bool(raw.get("auto_rotate", True))
        self.trash = [str(p) for p in raw.get("trash") or [] if isinstance(p, str)]
        if self.trash:
            self._empty_trash()
        if self.accounts and not self.get(self.current_id):
            self.current_id = self.accounts[0].id

    def save(self) -> None:
        payload = {
            "current_id": self.current_id,
            "auto_rotate": self.auto_rotate,
            "trash": self.trash,
            "accounts": [asdict(account) for account in self.accounts],
        }
        self.data_dir.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.path)

    def get(self, account_id: str) -> MetaAccount | None:
        return next((a for a in self.accounts if a.id == account_id), None)

    def current(self) -> MetaAccount | None:
        return self.get(self.current_id)

    def profile_dir(self, account: MetaAccount) -> Path:
        path = self.data_dir / account.profile
        path.mkdir(parents=True, exist_ok=True)
        return path

    def add(self, name: str) -> MetaAccount:
        account_id = uuid.uuid4().hex[:8]
        account = MetaAccount(id=account_id, name=name.strip() or f"Tài khoản {len(self.accounts) + 1}", profile=f"{PROFILES_DIR}/{account_id}")
        self.accounts.append(account)
        if not self.current_id:
            self.current_id = account.id
        self.save()
        return account

    def remove(self, account_id: str) -> None:
        account = self.get(account_id)
        if account is not None and account.profile not in self.trash:
            self.trash.append(account.profile)
        self.accounts = [a for a in self.accounts if a.id != account_id]
        if self.current_id == account_id:
            self.current_id = self.accounts[0].id if self.accounts else ""
        self.save()

    def _empty_trash(self) -> None:
        root = self.data_dir.resolve()
        left = []
        for rel in self.trash:
            path = (self.data_dir / rel).resolve()
            if root not in path.parents or any(a.profile == rel for a in self.accounts):
                continue
            shutil.rmtree(path, ignore_errors=True)
            if path.exists():
                left.append(rel)
        if left != self.trash:
            self.trash = left
            self.save()

    def reorder(self, ids: list[str]) -> None:
        by_id = {a.id: a for a in self.accounts}
        ordered = [by_id[i] for i in ids if i in by_id]
        self.accounts = ordered + [a for a in self.accounts if a not in ordered]
        self.save()

    def count_video(self, account_id: str, now: float | None = None) -> None:
        account = self.get(account_id)
        if account is None:
            return
        day = today_key(now)
        if account.videos_day != day:
            account.videos_day, account.videos_today = day, 0
        account.videos_today += 1
        account.videos_since_quota += 1
        self.save()

    def mark_quota(self, account_id: str, now: float | None = None) -> MetaAccount | None:
        account = self.get(account_id)
        if account is None:
            return None
        now = now or time.time()
        account.quota_until = now + META_QUOTA_COOLDOWN_HOURS * 3600
        account.quota_hits += 1
        account.last_quota_at = now
        account.last_quota_videos = account.videos_since_quota
        account.videos_since_quota = 0
        self.save()
        return account
