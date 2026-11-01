"""Chọn ảnh gốc hoặc bản MP4 phù hợp từ Asset API DVIDS."""

from __future__ import annotations

from typing import Any

from features.footage.domain.models import StockCandidate
from providers.stock.shared.candidate_utils import candidate_asset, to_float


ASSET_METADATA_KEY = "dvids_asset"


def select_dvids_download_url(candidate: StockCandidate) -> str:
    asset = candidate_asset(candidate, ASSET_METADATA_KEY)
    if candidate.item_type == "photos":
        return str(asset.get("image") or "").strip()
    selected = _select_video_file(asset.get("files"))
    return str(selected.get("src") or "").strip() if selected else ""


def _select_video_file(files: object) -> dict[str, Any]:
    if not isinstance(files, list):
        return {}
    valid = [
        item for item in files
        if isinstance(item, dict)
        and str(item.get("type") or "").lower().startswith("video/mp4")
        and str(item.get("src") or "").strip()
    ]
    if not valid:
        return {}
    landscape = [
        item for item in valid
        if (to_float(item.get("width")) or 0) >= (to_float(item.get("height")) or 0)
    ] or valid
    return min(
        landscape,
        key=lambda item: (
            abs((to_float(item.get("width")) or 0) - 1920),
            abs((to_float(item.get("height")) or 0) - 1080),
            -(to_float(item.get("bitrate")) or 0),
        ),
    )
