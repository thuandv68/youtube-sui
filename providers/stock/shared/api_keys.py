"""Xử lý danh sách API key nhập nhiều dòng, dùng chung cho các provider.

Đặt ở `providers/stock/shared/` (package rỗng, không import ngược) để `app/settings_service.py`
dùng được mà không tạo circular import với `providers/stock/pexels/__init__.py`.
"""

from __future__ import annotations

import re


_KEY_SPLIT_PATTERN = re.compile(r"[\s,;]+")


def parse_api_keys(value: object) -> list[str]:
    """Tách chuỗi settings (mỗi dòng 1 key) thành danh sách key, bỏ trùng và dòng trống."""
    if isinstance(value, (list, tuple)):
        raw_parts = [str(part) for part in value]
    else:
        raw_parts = _KEY_SPLIT_PATTERN.split(str(value or ""))

    keys: list[str] = []
    seen: set[str] = set()
    for part in raw_parts:
        key = part.strip()
        if key and key not in seen:
            seen.add(key)
            keys.append(key)
    return keys


def mask_key(key: str) -> str:
    """Rút gọn key khi ghi log (log có thể được gửi đi khi báo lỗi)."""
    clean = str(key or "").strip()
    if len(clean) <= 10:
        return "key ***"
    return f"key {clean[:6]}...{clean[-4:]}"
