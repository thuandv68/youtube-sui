"""Chọn file tải phù hợp từ response Pixabay."""

from __future__ import annotations

from typing import Any

from features.footage.domain.media_filters import is_landscape_16_9
from features.footage.domain.models import StockCandidate
from providers.stock.shared.candidate_utils import candidate_asset, to_float


# Field ảnh Pixabay được trả về, ưu tiên độ phân giải cao nhất có sẵn.
# fullHDURL/imageURL chỉ có ở một số API key được Pixabay cấp quyền mở rộng,
# nên phải fallback dần xuống largeImageURL (tối đa ~1280px với key thường).
PHOTO_URL_PRIORITY = ("fullHDURL", "imageURL", "largeImageURL", "webformatURL")
VIDEO_TIER_ORDER = ("large", "medium", "small", "tiny")
ASSET_METADATA_KEY = "pixabay_asset"


# Chọn direct URL download cho Pixabay.
def select_pixabay_download_url(candidate: StockCandidate) -> str:
    asset = candidate_asset(candidate, ASSET_METADATA_KEY)
    if candidate.item_type == "photos":
        for key in PHOTO_URL_PRIORITY:
            url = str(asset.get(key) or "").strip()
            if url:
                return url
        return ""

    video_tier = _select_video_tier(asset.get("videos"))
    return str(video_tier.get("url") or "").strip() if video_tier else ""


# Chọn tier video gần 1080p nhất trong số các tier landscape.
def _select_video_tier(videos: object) -> dict[str, Any]:
    if not isinstance(videos, dict):
        return {}
    valid_tiers = [
        tier
        for name in VIDEO_TIER_ORDER
        if isinstance((tier := videos.get(name)), dict)
        and to_float(tier.get("width")) is not None
        and to_float(tier.get("height")) is not None
    ]
    if not valid_tiers:
        return {}

    landscape_tiers = [
        tier for tier in valid_tiers if is_landscape_16_9(tier.get("width"), tier.get("height"))
    ] or [tier for tier in valid_tiers if to_float(tier.get("width")) >= to_float(tier.get("height"))]
    if not landscape_tiers:
        return {}

    return min(
        landscape_tiers,
        key=lambda tier: (
            abs((to_float(tier.get("width")) or 0) - 1920),
            abs((to_float(tier.get("height")) or 0) - 1080),
        ),
    )
