"""Helper dùng chung khi map response API thành candidate."""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlsplit

from features.footage.domain.models import StockCandidate


# Chuyển số an toàn, trả None nếu không parse được.
def to_float(value: object) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


# Tạo tiêu đề ngắn từ slug cuối URL, ví dụ ".../photo/stone-castle-10/" -> "Stone Castle".
def title_from_url(url: str) -> str:
    path = urlsplit(str(url or "")).path.strip("/")
    slug = path.split("/")[-1] if path else ""
    slug = re.sub(r"-\d+$", "", slug)
    words = [word for word in re.split(r"[-_]+", slug) if word]
    return " ".join(word.capitalize() for word in words)


# Lấy asset gốc của provider trong raw_metadata của candidate.
def candidate_asset(candidate: StockCandidate, metadata_key: str) -> dict[str, Any]:
    raw = candidate.raw_metadata if isinstance(candidate.raw_metadata, dict) else {}
    asset = raw.get(metadata_key) if isinstance(raw.get(metadata_key), dict) else raw
    return asset if isinstance(asset, dict) else {}
