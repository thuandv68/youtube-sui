"""Chọn file tải phù hợp từ response Pexels."""

from __future__ import annotations

from typing import Any

from features.footage.domain.media_filters import is_landscape_16_9
from features.footage.domain.models import StockCandidate
from providers.stock.shared.candidate_utils import candidate_asset, to_float


PHOTO_SRC_PRIORITY = ("original", "large2x", "large", "landscape")
ASSET_METADATA_KEY = "pexels_asset"


# Chọn direct URL download cho Pexels.
def select_pexels_download_url(candidate: StockCandidate) -> str:
    asset = candidate_asset(candidate, ASSET_METADATA_KEY)
    if candidate.item_type == "photos":
        src = asset.get("src") if isinstance(asset.get("src"), dict) else {}
        for key in PHOTO_SRC_PRIORITY:
            url = str(src.get(key) or "").strip()
            if url:
                return url
        return ""

    video_file = _select_video_file(asset.get("video_files"))
    return str(video_file.get("link") or "").strip() if video_file else ""


# Chọn video mp4 1080p hoặc gần nhất.
def _select_video_file(video_files: object) -> dict[str, Any]:
    if not isinstance(video_files, list):
        return {}
    valid_files = [
        item
        for item in video_files
        if isinstance(item, dict)
        and str(item.get("file_type") or "").lower().startswith("video/mp4")
        and to_float(item.get("width")) is not None
        and to_float(item.get("height")) is not None
    ]
    if not valid_files:
        return {}

    landscape_files = [
        item for item in valid_files if is_landscape_16_9(item.get("width"), item.get("height"))
    ] or [item for item in valid_files if to_float(item.get("width")) >= to_float(item.get("height"))]
    if not landscape_files:
        return {}

    return min(
        landscape_files,
        key=lambda item: (
            abs((to_float(item.get("width")) or 0) - 1920),
            abs((to_float(item.get("height")) or 0) - 1080),
            0 if str(item.get("quality") or "").lower() == "hd" else 1,
        ),
    )
