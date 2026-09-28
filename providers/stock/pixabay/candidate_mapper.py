"""Map response Pixabay về candidate chung."""

from __future__ import annotations

from typing import Any

from features.footage.domain.media_filters import duration_in_range, is_landscape_16_9
from features.footage.domain.models import StockCandidate, SearchInputRow, new_id
from providers.stock.pixabay.download_selector import select_pixabay_download_url
from providers.stock.shared.candidate_utils import title_from_url


# Map response Pixabay thành candidate chung.
def map_pixabay_candidates(
    raw_response: dict[str, Any],
    row: SearchInputRow,
    limit: int = 10,
    searched_query: str | None = None,
) -> list[StockCandidate]:
    if not isinstance(raw_response, dict) or limit <= 0:
        return []
    hits = raw_response.get("hits")
    if not isinstance(hits, list):
        return []

    candidates: list[StockCandidate] = []
    active_query = (searched_query or row.visual_query).strip()
    for hit in hits:
        if not isinstance(hit, dict):
            continue
        if row.item_type == "stock-video":
            if not duration_in_range(hit.get("duration"), row.min_media_length, row.max_media_length):
                continue
            if not _has_landscape_video_tier(hit.get("videos")):
                continue

        candidate = _map_photo(hit, row, active_query) if row.item_type == "photos" else _map_video(hit, row, active_query)
        if not candidate or not select_pixabay_download_url(candidate):
            continue
        candidates.append(candidate)
        if len(candidates) >= limit:
            break
    return candidates


# Pixabay video API không có param orientation -> tự kiểm tra landscape ở đây.
def _has_landscape_video_tier(videos: object) -> bool:
    if not isinstance(videos, dict):
        return False
    return any(
        isinstance(tier, dict) and is_landscape_16_9(tier.get("width"), tier.get("height"))
        for tier in videos.values()
    )


# Map một video Pixabay.
def _map_video(hit: dict[str, Any], row: SearchInputRow, searched_query: str) -> StockCandidate | None:
    item_url = str(hit.get("pageURL") or "").strip()
    if not item_url:
        return None
    # pageURL video Pixabay luôn dạng "https://pixabay.com/videos/id-<id>/", không có
    # slug mô tả như ảnh -> lấy title từ vài tag đầu thay vì parse URL.
    description = str(hit.get("tags") or "").strip()
    title = _title_from_tags(description) or f"{row.visual_query} video"
    videos = hit.get("videos") if isinstance(hit.get("videos"), dict) else {}
    thumbnail = ""
    for tier_name in ("medium", "large", "small", "tiny"):
        tier = videos.get(tier_name)
        if isinstance(tier, dict) and tier.get("thumbnail"):
            thumbnail = str(tier.get("thumbnail") or "").strip()
            break
    return StockCandidate(
        candidate_id=new_id("pixabay"),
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
        thumbnail_url=thumbnail,
        preview_video_url="",
        duration=str(hit.get("duration") or "").strip(),
        raw_metadata={
            "source": "pixabay_api",
            "provider": "pixabay",
            "pixabay_asset": hit,
            "detail_metadata": {
                "title": title,
                "description": description,
                "duration_seconds": hit.get("duration"),
            },
        },
        provider="pixabay",
    )


# Map một ảnh Pixabay.
def _map_photo(hit: dict[str, Any], row: SearchInputRow, searched_query: str) -> StockCandidate | None:
    item_url = str(hit.get("pageURL") or "").strip()
    if not item_url:
        return None
    title = title_from_url(item_url) or f"{row.visual_query} photo"
    # Pixabay ảnh cũng không có field mô tả nội dung riêng -> dùng "tags".
    description = str(hit.get("tags") or "").strip()
    return StockCandidate(
        candidate_id=new_id("pixabay"),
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
        thumbnail_url=str(hit.get("webformatURL") or hit.get("previewURL") or "").strip(),
        preview_video_url="",
        duration="",
        raw_metadata={
            "source": "pixabay_api",
            "provider": "pixabay",
            "pixabay_asset": hit,
            "detail_metadata": {
                "title": title,
                "description": description,
                "duration_seconds": None,
            },
        },
        provider="pixabay",
    )



# Tạo tiêu đề ngắn từ vài tag đầu (dùng cho video vì pageURL không có slug mô tả).
def _title_from_tags(tags: str, max_words: int = 4) -> str:
    words = [word.strip() for word in str(tags or "").split(",") if word.strip()]
    return " ".join(word.capitalize() for word in words[:max_words])
