"""Provider Wikimedia Commons cho workflow tìm và tải ảnh."""

from __future__ import annotations

from app.settings_service import AppSettings
from features.footage.domain.models import SearchInputRow, StockCandidate
from providers.stock.shared.cache import ApiResponseCache
from providers.stock.shared.paged_search import resolve_target_count, search_paged_assets
from providers.stock.wikimedia.candidate_mapper import map_wikimedia_candidates
from providers.stock.wikimedia.client import search_wikimedia_images


PROVIDER_NAME = "wikimedia"
# v2 tách cache cũ từng yêu cầu thumbnail 640px; bản hiện tại yêu cầu ảnh làm việc 1920px.
_cache = ApiResponseCache(f"{PROVIDER_NAME}_v2")


def search_wikimedia_assets(
    row: SearchInputRow,
    settings: AppSettings,
    target_count: int | None = None,
) -> list[StockCandidate]:
    """Tìm ảnh Commons; provider này không cần API key và không hỗ trợ video."""
    if row.item_type != "photos":
        raise ValueError("Wikimedia hiện chỉ hỗ trợ item_type=image/photos")

    def has_next_page(response: dict, per_page: int) -> bool:
        return isinstance(response, dict) and isinstance(response.get("continue"), dict)

    return search_paged_assets(
        row,
        resolve_target_count(settings.top_results_per_query, target_count),
        PROVIDER_NAME,
        _cache,
        fetch_page=search_wikimedia_images,
        map_candidates=lambda response, r, limit, query: map_wikimedia_candidates(
            response, r, limit=limit, searched_query=query
        ),
        has_next_page=has_next_page,
    )
