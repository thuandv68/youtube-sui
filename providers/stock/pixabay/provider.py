"""Pixabay provider for the search workflow."""

from __future__ import annotations

from app.settings_service import AppSettings
from features.footage.domain.models import StockCandidate, SearchInputRow
from providers.stock.pixabay.candidate_mapper import map_pixabay_candidates
from providers.stock.pixabay.client import search_pixabay_photos, search_pixabay_videos
from providers.stock.pixabay.query_builder import build_pixabay_query
from providers.stock.shared.cache import ApiResponseCache
from providers.stock.shared.paged_search import resolve_target_count, search_paged_assets


PROVIDER_NAME = "pixabay"
# Pixabay bắt buộc cache response 24h theo ToS - dùng TTL mặc định của ApiResponseCache.
_cache = ApiResponseCache(PROVIDER_NAME)


def search_pixabay_assets(
    row: SearchInputRow,
    settings: AppSettings,
    target_count: int | None = None,
) -> list[StockCandidate]:
    """Search Pixabay assets for one CSV row."""

    def fetch_page(query: str, per_page: int, page: int) -> dict:
        if row.item_type == "photos":
            return search_pixabay_photos(query, per_page, page, settings.pixabay_api_key)
        return search_pixabay_videos(query, per_page, page, settings.pixabay_api_key)

    # Pixabay không có field `next_page`; trang cuối trả ít hit hơn số yêu cầu.
    def has_next_page(response: dict, per_page: int) -> bool:
        hits = response.get("hits") if isinstance(response, dict) else None
        return isinstance(hits, list) and len(hits) >= per_page

    return search_paged_assets(
        row,
        resolve_target_count(settings.top_results_per_query, target_count),
        PROVIDER_NAME,
        _cache,
        fetch_page=fetch_page,
        map_candidates=lambda response, r, limit, query: map_pixabay_candidates(
            response, r, limit=limit, searched_query=query
        ),
        has_next_page=has_next_page,
        build_query=build_pixabay_query,
    )
