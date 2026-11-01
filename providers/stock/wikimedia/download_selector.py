"""Chọn URL ảnh gốc từ Wikimedia candidate."""

from __future__ import annotations

from features.footage.domain.models import StockCandidate
from providers.stock.shared.candidate_utils import candidate_asset


ASSET_METADATA_KEY = "wikimedia_asset"


def select_wikimedia_download_url(candidate: StockCandidate) -> str:
    asset = candidate_asset(candidate, ASSET_METADATA_KEY)
    # Commons rate-limit file gốc khi tải dồn; API đã tạo bản 1920px phù hợp video Full HD.
    return str(asset.get("download_url") or asset.get("thumbnail_url") or asset.get("original_url") or "").strip()
