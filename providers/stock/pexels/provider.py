"""Pexels provider for the search workflow."""

from __future__ import annotations

from typing import Callable

from app.settings_service import AppSettings
from features.footage.domain.models import StockCandidate, SearchInputRow
from providers.stock.pexels.candidate_mapper import map_pexels_candidates
from providers.stock.pexels.client import search_pexels_photos, search_pexels_videos
from providers.stock.pexels.key_pool import PexelsKeyPool
from providers.stock.shared.cache import ApiResponseCache
from providers.stock.shared.paged_search import resolve_target_count, search_paged_assets


PROVIDER_NAME = "pexels"
_cache = ApiResponseCache(PROVIDER_NAME)


def search_pexels_assets(
    row: SearchInputRow,
    settings: AppSettings,
    target_count: int | None = None,
    log: Callable[[str, str], None] | None = None,
) -> list[StockCandidate]:
    """Search Pexels assets for one CSV row."""
    # Dựng pool 1 lần cho cả lượt search để 3 trang dùng chung trạng thái hạn mức
    # (đổi key ở trang 1 thì trang 2, 3 dùng luôn key mới).
    key_pool = PexelsKeyPool.from_settings_value(settings.pexels_api_key)

    def fetch_page(query: str, per_page: int, page: int) -> dict:
        if row.item_type == "photos":
            return search_pexels_photos(query, per_page, page, key_pool)
        return search_pexels_videos(query, per_page, page, key_pool)

    candidates = search_paged_assets(
        row,
        resolve_target_count(settings.top_results_per_query, target_count),
        PROVIDER_NAME,
        _cache,
        fetch_page=fetch_page,
        map_candidates=lambda response, r, limit, query: map_pexels_candidates(
            response, r, limit=limit, searched_query=query
        ),
        # Pexels trả sẵn field `next_page` khi còn trang tiếp theo.
        has_next_page=lambda response, per_page: bool(response.get("next_page")),
    )
    if log is not None:
        _log_key_usage(key_pool, log)
    return candidates


def _log_key_usage(key_pool: PexelsKeyPool, log: Callable[[str, str], None]) -> None:
    """Báo key đang dùng + hạn mức còn lại, và cảnh báo khi có key đã cạn."""
    available = key_pool.available_keys()
    if not available:
        log("ERROR", f"Pexels: cả {len(key_pool.keys)} key đều hết hạn mức.")
        return
    exhausted = len(key_pool.keys) - len(available)
    message = f"Pexels: dùng {key_pool.describe(available[0])}"
    if exhausted:
        message += f" (đã chuyển key, {exhausted}/{len(key_pool.keys)} key hết hạn mức)"
    log("INFO", message)
