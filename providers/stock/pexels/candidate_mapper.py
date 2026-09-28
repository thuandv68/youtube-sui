"""Map response Pexels về candidate chung."""

from __future__ import annotations

from typing import Any

from features.footage.domain.media_filters import duration_in_range
from features.footage.domain.models import StockCandidate, SearchInputRow, new_id
from providers.stock.pexels.download_selector import select_pexels_download_url
from providers.stock.shared.candidate_utils import title_from_url


# Map response Pexels thành candidate chung.
def map_pexels_candidates(
    raw_response: dict[str, Any],
    row: SearchInputRow,
    limit: int = 10,
    searched_query: str | None = None,
) -> list[StockCandidate]:
    if not isinstance(raw_response, dict) or limit <= 0:
        return []
    assets = raw_response.get("photos") if row.item_type == "photos" else raw_response.get("videos")
    if not isinstance(assets, list):
        return []

    candidates: list[StockCandidate] = []
    active_query = (searched_query or row.visual_query).strip()
    for asset in assets:
        if not isinstance(asset, dict):
            continue
        if row.item_type == "stock-video" and not duration_in_range(
            asset.get("duration"),
            row.min_media_length,
            row.max_media_length,
        ):
            continue

        candidate = _map_photo(asset, row, active_query) if row.item_type == "photos" else _map_video(asset, row, active_query)
        if not candidate or not select_pexels_download_url(candidate):
            continue
        candidates.append(candidate)
        if len(candidates) >= limit:
            break
    return candidates


# Map một video Pexels.
def _map_video(asset: dict[str, Any], row: SearchInputRow, searched_query: str) -> StockCandidate | None:
    item_url = str(asset.get("url") or "").strip()
    if not item_url:
        return None
    title = title_from_url(item_url) or f"{row.visual_query} video"
    # Pexels video API không có field mô tả nội dung (không có "alt"/"description"),
    # chỉ có thông tin người quay (user.name/url) - để trống thay vì nhét info credit
    # vào description, tránh gây hiểu nhầm đó là mô tả nội dung asset.
    description = ""
    return StockCandidate(
        candidate_id=new_id("pexels"),
        source_row_id=row.row_id,
        source_row_number=row.row_number,
        beat_id=row.beat_id,
        asset_id=row.asset_id,
        main_idea=row.main_idea,
        visual_query=row.visual_query,
        avoid=row.avoid,
        search_query=searched_query,
        title=title,
        item_url=item_url,
        item_type="stock-video",
        thumbnail_url=str(asset.get("image") or "").strip(),
        preview_video_url="",
        duration=str(asset.get("duration") or "").strip(),
        raw_metadata={
            "source": "pexels_api",
            "provider": "pexels",
            "pexels_asset": asset,
            "detail_metadata": {
                "title": title,
                "description": description,
                "duration_seconds": asset.get("duration"),
            },
        },
        provider="pexels",
    )


# Map một ảnh Pexels.
def _map_photo(asset: dict[str, Any], row: SearchInputRow, searched_query: str) -> StockCandidate | None:
    item_url = str(asset.get("url") or "").strip()
    if not item_url:
        return None
    src = asset.get("src") if isinstance(asset.get("src"), dict) else {}
    # "alt" của Pexels là 1 câu mô tả đầy đủ nội dung ảnh (giống description bên Envato),
    # không phải tên ngắn -> dùng làm description; title lấy từ slug URL cho ngắn gọn,
    # nhất quán với cách đặt title của video.
    title = title_from_url(item_url) or f"{row.visual_query} photo"
    description = str(asset.get("alt") or "").strip()
    return StockCandidate(
        candidate_id=new_id("pexels"),
        source_row_id=row.row_id,
        source_row_number=row.row_number,
        beat_id=row.beat_id,
        asset_id=row.asset_id,
        main_idea=row.main_idea,
        visual_query=row.visual_query,
        avoid=row.avoid,
        search_query=searched_query,
        title=title,
        item_url=item_url,
        item_type="photos",
        thumbnail_url=str(src.get("landscape") or src.get("medium") or "").strip(),
        preview_video_url="",
        duration="",
        raw_metadata={
            "source": "pexels_api",
            "provider": "pexels",
            "pexels_asset": asset,
            "detail_metadata": {
                "title": title,
                "description": description,
                "duration_seconds": None,
            },
        },
        provider="pexels",
    )


