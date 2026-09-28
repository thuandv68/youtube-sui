"""Cache response API dùng chung cho các provider (Pexels, Pixabay).

Mỗi provider có thư mục cache riêng theo `namespace` nhưng dùng chung logic đọc/ghi
và TTL mặc định 24h — Pixabay bắt buộc cache 24h theo ToS, Pexels dùng để tiết kiệm quota.
"""

from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path
from typing import Any

from app.paths import user_data_dir


DEFAULT_CACHE_TTL_SECONDS = 24 * 60 * 60


class ApiResponseCache:
    """Cache JSON response ra file, tách thư mục theo từng provider."""

    def __init__(self, namespace: str, ttl_seconds: int = DEFAULT_CACHE_TTL_SECONDS) -> None:
        self.namespace = namespace
        self.ttl_seconds = ttl_seconds

    # Đọc cache nếu còn hạn.
    def get(self, cache_key: str) -> dict[str, Any] | None:
        path = self._cache_path(cache_key)
        if not path.is_file():
            return None
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return None
        created_at = float(payload.get("created_at") or 0)
        if time.time() - created_at > self.ttl_seconds:
            return None
        data = payload.get("data")
        return data if isinstance(data, dict) else None

    # Ghi response vào cache.
    def save(self, cache_key: str, data: dict[str, Any]) -> None:
        path = self._cache_path(cache_key)
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = {"created_at": time.time(), "data": data}
        path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

    # Lấy path file cache của provider.
    def _cache_path(self, cache_key: str) -> Path:
        return user_data_dir() / f"{self.namespace}_cache" / f"{cache_key}.json"


# Tạo key cache ổn định từ các thành phần của request.
def build_cache_key(*parts: object) -> str:
    text = "|".join(str(part or "").strip().lower() for part in parts)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()
