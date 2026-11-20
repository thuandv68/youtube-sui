"""Quản lý nhiều Pexels API key và tự chuyển key khi hết hạn mức.

Pexels có ĐỒNG THỜI 2 hạn mức: **200 request/giờ** và **20.000 request/tháng**
(key trả phí có thể cao hơn - key đang dùng là 25.000/tháng).

Header chỉ cho biết hạn mức THÁNG, và chỉ xuất hiện trên response thành công:
    x-ratelimit-limit      tổng hạn mức tháng
    x-ratelimit-remaining  số request còn lại trong tháng
    x-ratelimit-reset      Unix timestamp lúc chu kỳ tháng lăn qua

Hạn mức GIỜ không có header nào phản ánh, và response 429 cũng không kèm header,
nên phải tự đếm số request theo giờ ở phía client. Khi vẫn dính 429 dù còn nhiều
hạn mức tháng thì hiểu là chạm trần theo giờ -> chỉ tạm nghỉ key đó một lúc, tuyệt
đối không khoá tới tận kỳ reset tháng.

Trạng thái từng key lưu ở `data/pexels_key_state.json` để lần chạy sau không phải
dò lại những key đã cạn.
"""

from __future__ import annotations

import hashlib
import json
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

from app.atomic_io import write_text_atomic
from app.paths import user_data_dir
from providers.stock.shared.api_keys import mask_key, parse_api_keys


STATE_FILE_NAME = "pexels_key_state.json"
# Đổi key sớm một nhịp thay vì dùng đến request cuối cùng, tránh lỡ nhịp giữa chừng.
LOW_QUOTA_THRESHOLD = 5

# Hạn mức theo giờ của Pexels (tài liệu: 200/giờ). Không có header nào báo, phải tự đếm.
HOURLY_REQUEST_LIMIT = 200
HOURLY_WINDOW_SECONDS = 3600
# Nghỉ key khi dính 429 do trần giờ; hết khoảng này thì thử lại thay vì chờ hết tháng.
HOURLY_COOLDOWN_SECONDS = 900
# Còn nhiều hơn mức này trong tháng thì 429 gần như chắc chắn là do trần giờ.
MONTHLY_QUOTA_SANITY_FLOOR = 50


@dataclass
class KeyState:
    """Hạn mức của 1 key: phần tháng đọc từ header, phần giờ tự đếm ở client."""

    # --- Hạn mức tháng (từ response header) ---
    remaining: int | None = None
    limit: int | None = None
    reset_at: float = 0.0
    updated_at: float = 0.0
    # --- Hạn mức giờ (tự đếm, Pexels không trả header) ---
    hourly_used: int = 0
    hour_started_at: float = 0.0
    # Mốc hết nghỉ sau khi dính 429 do chạm trần giờ.
    cooldown_until: float = 0.0

    def monthly_available(self, now: float) -> bool:
        """Còn hạn mức tháng không (hoặc đã qua mốc reset tháng)."""
        if self.remaining is None or self.remaining > LOW_QUOTA_THRESHOLD:
            return True
        return bool(self.reset_at) and now >= self.reset_at

    def hourly_used_in_window(self, now: float) -> int:
        """Số request đã dùng trong cửa sổ 1 giờ hiện tại (hết giờ thì đếm lại từ 0)."""
        if not self.hour_started_at or now - self.hour_started_at >= HOURLY_WINDOW_SECONDS:
            return 0
        return self.hourly_used

    def hourly_available(self, now: float) -> bool:
        return self.hourly_used_in_window(now) < HOURLY_REQUEST_LIMIT - LOW_QUOTA_THRESHOLD

    def is_available(self, now: float | None = None) -> bool:
        """Key dùng được khi còn cả hạn mức tháng lẫn hạn mức giờ và không đang nghỉ."""
        moment = now if now is not None else time.time()
        if self.cooldown_until and moment < self.cooldown_until:
            return False
        return self.monthly_available(moment) and self.hourly_available(moment)


@dataclass
class PexelsKeyPool:
    """Danh sách key theo thứ tự ưu tiên kèm hạn mức còn lại của từng key."""

    keys: list[str] = field(default_factory=list)
    states: dict[str, KeyState] = field(default_factory=dict)
    state_path: Path | None = None

    @classmethod
    def from_settings_value(cls, value: object, state_path: Path | None = None) -> "PexelsKeyPool":
        keys = parse_api_keys(value)
        path = state_path if state_path is not None else default_state_path()
        return cls(keys=keys, states=_load_states(path, keys), state_path=path)

    def available_keys(self) -> list[str]:
        """Các key còn hạn mức, giữ nguyên thứ tự người dùng nhập."""
        now = time.time()
        return [key for key in self.keys if self.states.get(key, KeyState()).is_available(now)]

    def record_request(self, key: str) -> None:
        """Đếm 1 request vừa gửi bằng key này (phục vụ hạn mức theo giờ)."""
        now = time.time()
        state = self.states.setdefault(key, KeyState())
        if not state.hour_started_at or now - state.hour_started_at >= HOURLY_WINDOW_SECONDS:
            state.hour_started_at = now
            state.hourly_used = 0
        state.hourly_used += 1

    def record_usage(self, key: str, remaining: object, limit: object, reset_at: object) -> None:
        """Ghi lại hạn mức tháng đọc được từ header sau mỗi lần gọi API thành công."""
        state = self.states.setdefault(key, KeyState())
        state.remaining = _to_int(remaining)
        state.limit = _to_int(limit)
        state.reset_at = float(_to_int(reset_at) or 0)
        state.updated_at = time.time()
        # Gọi được nghĩa là chưa bị chặn -> bỏ trạng thái nghỉ nếu còn sót.
        state.cooldown_until = 0.0
        self.save()

    def mark_rate_limited(self, key: str, reset_at: object = 0) -> None:
        """Xử lý 429. Response 429 không kèm header nên phải tự suy ra chạm trần nào.

        Còn nhiều hạn mức tháng mà vẫn 429 => chạm trần theo giờ, chỉ cho key nghỉ
        một lúc rồi dùng lại. Ngược lại mới coi là cạn hạn mức tháng.
        """
        now = time.time()
        state = self.states.setdefault(key, KeyState())
        state.updated_at = now

        parsed_reset = float(_to_int(reset_at) or 0)
        if parsed_reset:
            state.reset_at = parsed_reset

        monthly_left = state.remaining
        hit_monthly_cap = monthly_left is not None and monthly_left <= MONTHLY_QUOTA_SANITY_FLOOR
        if hit_monthly_cap:
            state.remaining = 0
        else:
            # Trần giờ: đánh dấu đã dùng hết lượt của giờ này + cho nghỉ ngắn.
            state.hour_started_at = state.hour_started_at or now
            state.hourly_used = max(state.hourly_used, HOURLY_REQUEST_LIMIT)
            state.cooldown_until = now + HOURLY_COOLDOWN_SECONDS
        self.save()

    def describe(self, key: str) -> str:
        """Mô tả hạn mức tháng + giờ của 1 key để ghi log."""
        state = self.states.get(key)
        if state is None:
            return f"{mask_key(key)} (chưa rõ hạn mức)"
        now = time.time()
        hourly_left = max(0, HOURLY_REQUEST_LIMIT - state.hourly_used_in_window(now))
        if state.remaining is None:
            monthly = "tháng: chưa rõ"
        elif state.limit:
            monthly = f"tháng: {state.remaining}/{state.limit}"
        else:
            monthly = f"tháng: {state.remaining}"
        return f"{mask_key(key)} ({monthly}, giờ: {hourly_left}/{HOURLY_REQUEST_LIMIT})"

    def save(self) -> None:
        if self.state_path is None:
            return
        try:
            self.state_path.parent.mkdir(parents=True, exist_ok=True)
            payload = {
                key_fingerprint(key): asdict(state)
                for key, state in self.states.items()
                if key in self.keys
            }
            write_text_atomic(self.state_path, json.dumps(payload, ensure_ascii=False, indent=2))
        except Exception:
            # Lưu trạng thái chỉ để tối ưu; hỏng file không được làm gãy luồng search.
            pass




def key_fingerprint(key: str) -> str:
    """Định danh key để lưu state - băm thay vì lưu key gốc, vì file state nhỏ
    này hay được gửi kèm khi báo lỗi, không nên lộ key thật."""
    return hashlib.sha256(str(key or "").strip().encode("utf-8")).hexdigest()[:16]


def default_state_path() -> Path:
    return user_data_dir() / STATE_FILE_NAME


def _load_states(path: Path | None, keys: list[str]) -> dict[str, KeyState]:
    if path is None or not path.is_file():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}
    if not isinstance(raw, dict):
        return {}

    states: dict[str, KeyState] = {}
    for key in keys:
        entry = raw.get(key_fingerprint(key))
        if isinstance(entry, dict):
            states[key] = KeyState(
                remaining=_to_int(entry.get("remaining")),
                limit=_to_int(entry.get("limit")),
                reset_at=float(_to_int(entry.get("reset_at")) or 0),
                updated_at=float(_to_int(entry.get("updated_at")) or 0),
                hourly_used=_to_int(entry.get("hourly_used")) or 0,
                hour_started_at=float(_to_int(entry.get("hour_started_at")) or 0),
                cooldown_until=float(_to_int(entry.get("cooldown_until")) or 0),
            )
    return states


def _to_int(value: object) -> int | None:
    if value is None or value == "":
        return None
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return None
