"""Danh sách tài khoản Muse (mỗi tài khoản một profile trình duyệt) và quy tắc chọn tài khoản khi xoay vòng.

Muse có 2 hạn mức (Cài đặt > Chung > Mức sử dụng, kiểm chứng 2026-10-13):
- Free plan: hạn mức tuần, đặt lại mỗi tuần một lần ("Weekly limit resets on Oct 17").
- Additional tokens: không hết hạn, Muse tự trừ vào đây khi hạn mức tuần đã hết.
Quy tắc: dùng hết hạn mức tuần của mọi tài khoản trước, chỉ khi tất cả đã hết tuần mới dùng tokens.

Cookie không lưu ở đây: nằm trong profile của từng tài khoản (Chromium tự làm mới cookie phiên).
File này chỉ giữ tên, thứ tự, hạn mức đọc được lần gần nhất và bộ đếm video.
"""

from __future__ import annotations

import json
import re
import shutil
import time
import uuid
from dataclasses import asdict, dataclass, fields
from datetime import date, datetime, timedelta
from pathlib import Path

from app.atomic_io import write_text_atomic

ACCOUNTS_FILE_NAME = "muse_accounts.json"
# Profile Muse trước khi có nhiều tài khoản: thành tài khoản đầu tiên, không phải đăng nhập lại.
LEGACY_PROFILE = "muse_profile"
PROFILES_DIR = "muse_profiles"
# Không đọc được ngày đặt lại thì coi hạn mức tuần quay lại sau chừng này.
WEEK_SECONDS = 7 * 24 * 3600
RESET_RECHECK_SECONDS = 3600

STATUS_READY = "ready"
STATUS_WEEKLY_OUT = "weekly_out"
STATUS_ALL_OUT = "all_out"
STATUS_INVALID = "invalid"

_EN_MONTHS = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}


@dataclass
class MuseAccount:
    id: str
    name: str
    profile: str
    free_percent: int | None = None
    free_reset_at: float = 0.0
    tokens_percent: int | None = None
    tokens_note: str = ""
    usage_checked_at: float = 0.0
    # Muse báo chưa đăng nhập khi mở bằng profile này: cookie hết hiệu lực, phải cập nhật.
    cookie_invalid: bool = False
    # Hạn của cookie phiên (hatch_sess) lúc nhập; 0 = không rõ.
    cookie_expires: float = 0.0
    videos_day: str = ""
    videos_today: int = 0
    # Bỏ chọn = không xoay vòng sang tài khoản này (vẫn dùng được khi chọn tay).
    enabled: bool = True
    # Muse báo hết lượt video 24 giờ: không dùng tài khoản này tới thời điểm này (0 = không bị khóa).
    video_limit_until: float = 0.0
    # Muse báo tính năng tạo video không khả dụng ở quốc gia/khu vực của tài khoản: không xoay vòng sang tài khoản
    # này nữa cho tới khi người dùng bấm đặt lại trạng thái.
    region_blocked: bool = False
    # Email đăng nhập và link đọc OTP (khi thêm bằng dòng thông tin tài khoản); để nhận ra tài khoản trùng khi dán lại.
    email: str = ""
    otp_url: str = ""
    # Meta chặn đăng nhập bằng trạm kiểm tra bảo mật (checkpoint: xác minh là người thật): tool không tự đăng nhập lại
    # tài khoản này nữa cho tới khi người dùng xác minh tay rồi bấm "Đặt lại trạng thái".
    login_checkpoint: bool = False

    def weekly_available(self, now: float) -> bool:
        if self.free_percent is None or self.free_percent < 100:
            return True
        return bool(self.free_reset_at) and now >= self.free_reset_at

    def exhausted(self) -> bool:
        """Đã hết lượt (hạn mức tuần đầy hoặc bị khóa hết lượt video): tool tự bỏ tick khi đang tạo, tự tick lại khi
        tới ngày đặt lại."""
        return (self.free_percent is not None and self.free_percent >= 100) or self.video_limit_until > 0

    def tokens_available(self) -> bool:
        return self.tokens_percent is None or self.tokens_percent < 100

    def status(self, now: float) -> str:
        if self.cookie_invalid:
            return STATUS_INVALID
        if self.weekly_available(now):
            return STATUS_READY
        return STATUS_WEEKLY_OUT if self.tokens_available() else STATUS_ALL_OUT

    def videos_on(self, day: str) -> int:
        return self.videos_today if self.videos_day == day else 0


def earliest_reset(accounts: list[MuseAccount]) -> float:
    # Gồm cả tài khoản tool tự bỏ tick vì hết lượt (tới ngày đặt lại sẽ tự tick lại).
    resets = [
        a.free_reset_at for a in accounts
        if (a.enabled or a.exhausted()) and not a.cookie_invalid and not a.region_blocked and a.free_reset_at
    ]
    return min(resets) if resets else 0.0


def parse_reset_date(text: str, now: float) -> float:
    """Ngày đặt lại hạn mức tuần trong chữ của Muse (tiếng Anh "Oct 17", tiếng Việt "17 thg 10", "17/10")."""
    lowered = text.lower()
    day = month = 0
    match = re.search(r"\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+(\d{1,2})\b", lowered)
    if match:
        month, day = _EN_MONTHS[match.group(1)], int(match.group(2))
    else:
        match = re.search(r"\b(\d{1,2})\s*(?:thg|tháng)\s*(\d{1,2})\b", lowered) or re.search(r"\b(\d{1,2})/(\d{1,2})\b", lowered)
        if match:
            day, month = int(match.group(1)), int(match.group(2))
    if not (1 <= month <= 12 and 1 <= day <= 31):
        return 0.0
    today = datetime.fromtimestamp(now).date()
    try:
        reset = date(today.year, month, day)
    except ValueError:
        return 0.0
    # "Oct 17" đọc vào tháng 12 là tháng 10 năm sau; lùi 1 ngày cho trường hợp đúng hôm đặt lại.
    if reset < today - timedelta(days=1):
        try:
            reset = date(today.year + 1, month, day)
        except ValueError:
            return 0.0
    return datetime.combine(reset, datetime.min.time()).timestamp()


def apply_usage(account: MuseAccount, rows: list[dict], now: float) -> None:
    """Ghi hạn mức đọc từ Cài đặt Muse: thanh thứ nhất là Free plan, thanh thứ hai (nếu có) là Additional tokens."""
    if rows:
        account.free_percent = _percent(rows[0])
        reset = parse_reset_date(str(rows[0].get("text") or ""), now)
        if account.free_percent is not None and account.free_percent >= 100:
            # Ngày đặt lại là hôm nay nhưng vẫn 100%: Muse đặt lại theo giờ trong ngày, chưa tới giờ → kiểm tra lại sau 1 giờ.
            if reset and reset <= now:
                reset = now + RESET_RECHECK_SECONDS
            account.free_reset_at = reset or (account.free_reset_at if account.free_reset_at > now else now + WEEK_SECONDS)
        else:
            account.free_reset_at = reset
    if len(rows) > 1:
        account.tokens_percent = _percent(rows[1])
        note = re.search(r"\(([^)]*)\)", str(rows[1].get("text") or ""))
        account.tokens_note = note.group(1).strip() if note else ""
    elif rows:
        # Chỉ có thanh Free plan: tài khoản không có Additional tokens, hết tuần là hết hẳn.
        account.tokens_percent = 100
        account.tokens_note = "không có tokens"
    account.usage_checked_at = now


_TOKEN_UNITS = {
    "tỷ": 1e9, "billion": 1e9, "b": 1e9,
    "triệu": 1e6, "million": 1e6, "m": 1e6,
    "nghìn": 1e3, "ngàn": 1e3, "thousand": 1e3, "k": 1e3,
}
_TOKEN_RE = re.compile(r"(\d+(?:[.,]\d+)*)\s*(tỷ|triệu|nghìn|ngàn|billion|million|thousand|[bmk])?(?![a-zà-ỹ])", re.IGNORECASE)


def tokens_left_label(account: MuseAccount) -> str:
    """Số token còn lại dạng gọn ("2.2B token", "12.5K token", "0 token") từ chữ Muse ghi trong tokens_note.

    Muse viết "còn 2,2 tỷ token" (tiếng Việt, dấu phẩy thập phân) hoặc "353M tokens left"; không có tokens → "0 token".
    Chưa đọc hạn mức → "".
    """
    note = (account.tokens_note or "").strip()
    if not note:
        return "0 token" if account.tokens_percent is not None and account.tokens_percent >= 100 else ""
    match = _TOKEN_RE.search(note)
    if not match:
        return "0 token" if re.search(r"không có|no tokens|0 token", note, re.IGNORECASE) else note
    raw, unit = match.group(1), (match.group(2) or "").lower()
    vietnamese = unit in ("tỷ", "triệu", "nghìn", "ngàn") or "còn" in note.lower()
    # Tiếng Việt: "2,2" là 2.2 và "1.500" là 1500; tiếng Anh: "1,500" là 1500.
    number = raw.replace(".", "").replace(",", ".") if vietnamese else raw.replace(",", "")
    try:
        value = float(number) * _TOKEN_UNITS.get(unit, 1)
    except ValueError:
        return note
    for size, suffix in ((1e9, "B"), (1e6, "M"), (1e3, "K")):
        if value >= size:
            text = f"{value / size:.1f}".rstrip("0").rstrip(".")
            return f"{text}{suffix} token"
    return f"{int(value)} token"


def _percent(row: dict) -> int | None:
    try:
        return max(0, min(100, round(float(row.get("percent")))))
    except (TypeError, ValueError):
        return None


class MuseAccountStore:
    """Đọc/ghi `data/muse_accounts.json`; thứ tự trong danh sách là thứ tự ưu tiên."""

    def __init__(self, data_dir: Path) -> None:
        self.data_dir = data_dir
        self.path = data_dir / ACCOUNTS_FILE_NAME
        self.accounts: list[MuseAccount] = []
        self.current_id = ""
        # Tài khoản của luồng Muse 2, 3... (chế độ Muse ×N): số luồng → id; "" = luồng đó tự chọn khi chạy.
        # Luồng 1 dùng current_id. Trong file ghi thành "lane2_id", "lane3_id"...
        self.lane_ids: dict[int, str] = {}
        self.auto_rotate = True
        # Profile của tài khoản đã xóa: đang mở thì chưa xóa được, xóa ở lần mở app sau.
        self.trash: list[str] = []
        self.load()

    def load(self) -> None:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            raw = {}
        known = {f.name for f in fields(MuseAccount)}
        self.accounts = [
            MuseAccount(**{k: v for k, v in item.items() if k in known})
            for item in raw.get("accounts") or []
            if isinstance(item, dict) and item.get("id") and item.get("profile")
        ]
        self.current_id = str(raw.get("current_id") or "")
        self.lane_ids = {
            int(m.group(1)): str(value or "") for key, value in raw.items() if (m := re.fullmatch(r"lane(\d+)_id", key))
        }
        self.auto_rotate = bool(raw.get("auto_rotate", True))
        self.trash = [str(p) for p in raw.get("trash") or [] if isinstance(p, str)]
        if self.trash:
            self._empty_trash()
        if "accounts" not in raw and (self.data_dir / LEGACY_PROFILE).is_dir():
            self.accounts.append(MuseAccount(id="legacy", name="Tài khoản 1", profile=LEGACY_PROFILE))
            self.current_id = "legacy"
            self.save()
        if self.accounts and not self.get(self.current_id):
            self.current_id = self.accounts[0].id

    def save(self) -> None:
        payload = {
            "current_id": self.current_id,
            **{f"lane{lane}_id": account_id for lane, account_id in sorted(self.lane_ids.items())},
            "auto_rotate": self.auto_rotate,
            "trash": self.trash,
            "accounts": [asdict(account) for account in self.accounts],
        }
        write_text_atomic(self.path, json.dumps(payload, ensure_ascii=False, indent=2), keep_backup=True)

    def get(self, account_id: str) -> MuseAccount | None:
        return next((a for a in self.accounts if a.id == account_id), None)

    def current(self) -> MuseAccount | None:
        return self.get(self.current_id)

    def lane_account(self, lane: int) -> str:
        """Id tài khoản luồng Muse `lane` (1 = luồng chính) đang dùng; "" khi chưa có."""
        return self.current_id if lane <= 1 else self.lane_ids.get(lane, "")

    def set_lane_account(self, lane: int, account_id: str) -> None:
        if lane <= 1:
            self.current_id = account_id
        else:
            self.lane_ids[lane] = account_id

    def profile_dir(self, account: MuseAccount) -> Path:
        path = self.data_dir / account.profile
        path.mkdir(parents=True, exist_ok=True)
        return path

    def add(self, name: str) -> MuseAccount:
        account_id = uuid.uuid4().hex[:8]
        account = MuseAccount(id=account_id, name=name.strip() or f"Tài khoản {len(self.accounts) + 1}", profile=f"{PROFILES_DIR}/{account_id}")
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
        for lane, lane_account in self.lane_ids.items():
            if lane_account == account_id:
                self.lane_ids[lane] = ""
        self.save()

    def remove_all(self) -> int:
        """Xóa toàn bộ tài khoản trong một lần lưu; profile được dọn ở lần mở app sau."""
        count = len(self.accounts)
        for account in self.accounts:
            if account.profile not in self.trash:
                self.trash.append(account.profile)
        self.accounts = []
        self.current_id = ""
        self.lane2_id = ""
        self.lane3_id = ""
        self.save()
        return count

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
        day = time.strftime("%Y-%m-%d", time.localtime(now or time.time()))
        if account.videos_day != day:
            account.videos_day, account.videos_today = day, 0
        account.videos_today += 1
        self.save()
