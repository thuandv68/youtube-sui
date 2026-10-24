"""Phiên đăng nhập Envato bằng file cookie (.txt): chỉ một tài khoản, không xoay vòng.

Cookie không lưu ở đây mà nằm trong profile browser Envato (Chromium tự làm mới). File này chỉ nhớ
đường dẫn file cookie và thông tin lần nạp gần nhất để biết file đã đổi chưa.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, fields
from pathlib import Path

SESSION_FILE_NAME = "envato_session.json"
COOKIE_DOMAIN = ".envato.com"
# Cookie đăng nhập của Envato (token ~700 ký tự, hạn 14 ngày, kiểm chứng 2026-10-19 từ export Cookie-Editor).
SESSION_COOKIES = ("envatoid", "_envatoid")
# Phiên SSO trên account.envato.com (host-only, httpOnly): thiếu thì vào được lúc đầu nhờ envatoid nhưng
# Envato xác thực lại thất bại và đăng xuất. Cookie-Editor ở tab app.envato.com không export cookie này.
SSO_COOKIE = "envatosession"


@dataclass
class EnvatoSession:
    cookie_file: str = ""
    # mtime của file lúc nạp gần nhất: khác thì file đã được cập nhật.
    file_mtime: float = 0.0
    imported_at: float = 0.0
    cookie_count: int = 0
    # Hạn cookie đăng nhập (SESSION_COOKIES) lúc nạp; 0 = không rõ.
    cookie_expires: float = 0.0
    # Lần nạp gần nhất có SSO_COOKIE không.
    has_sso: bool = True
    auto_reload: bool = True

    def file_path(self) -> Path | None:
        return Path(self.cookie_file) if self.cookie_file else None

    def file_changed(self) -> bool:
        """File cookie đã sửa sau lần nạp gần nhất (hoặc chưa nạp lần nào)."""
        path = self.file_path()
        if path is None or not path.is_file():
            return False
        return abs(path.stat().st_mtime - self.file_mtime) > 0.5


class EnvatoSessionStore:
    def __init__(self, data_dir: Path) -> None:
        self.path = data_dir / SESSION_FILE_NAME
        self.session = self._load()

    def _load(self) -> EnvatoSession:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return EnvatoSession()
        if not isinstance(raw, dict):
            return EnvatoSession()
        names = {f.name for f in fields(EnvatoSession)}
        try:
            return EnvatoSession(**{k: v for k, v in raw.items() if k in names})
        except TypeError:
            return EnvatoSession()

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(asdict(self.session), ensure_ascii=False, indent=2), encoding="utf-8")
