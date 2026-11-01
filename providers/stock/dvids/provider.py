"""Provider DVIDS cho workflow footage."""

from __future__ import annotations

from app.settings_service import AppSettings
from features.footage.domain.models import SearchInputRow, StockCandidate
from providers.stock.dvids.candidate_mapper import map_dvids_candidates
from providers.stock.dvids.client import get_dvids_asset, search_dvids_media
from providers.stock.shared.cache import ApiResponseCache
from providers.stock.shared.paged_search import resolve_target_count, search_paged_assets


PROVIDER_NAME = "dvids"
_cache = ApiResponseCache(f"{PROVIDER_NAME}_v1")


def search_dvids_assets(
    row: SearchInputRow,
    settings: AppSettings,
    target_count: int | None = None,
) -> list[StockCandidate]:
    """Tìm DVIDS và hydrate từng kết quả qua Asset API để có direct URL."""
    api_key = str(settings.dvids_api_key or "").strip()
    if row.item_type not in {"photos", "stock-video"}:
        raise ValueError("DVIDS chỉ hỗ trợ item_type=image/photos hoặc footage/stock-video")
    media_type = "image" if row.item_type == "photos" else "video"

    def fetch_page(query: str, per_page: int, page: int) -> dict:
        response = search_dvids_media(query, per_page, page, api_key, media_type)
        results = response.get("results") if isinstance(response, dict) else None
        if isinstance(results, list):
            for summary in results:
                if not isinstance(summary, dict):
                    continue
                asset_id = str(summary.get("id") or "").strip()
                if asset_id:
                    try:
                        summary["_asset_detail"] = get_dvids_asset(asset_id, api_key)
                    except RuntimeError as exc:
                        # Một asset có thể vừa bị gỡ/unpublish giữa search và detail call.
                        # Bỏ riêng asset đó thay vì làm hỏng cả beat.
                        summary["_asset_error"] = str(exc)
        return response

    def has_next_page(response: dict, per_page: int) -> bool:
        info = response.get("page_info") if isinstance(response, dict) else None
        results = response.get("results") if isinstance(response, dict) else None
        if not isinstance(info, dict) or not isinstance(results, list):
            return False
        total = int(info.get("total_results") or 0)
        return len(results) >= per_page and total > per_page

    return search_paged_assets(
        row,
        resolve_target_count(settings.top_results_per_query, target_count),
        PROVIDER_NAME,
        _cache,
        fetch_page=fetch_page,
        map_candidates=lambda response, r, limit, query: map_dvids_candidates(
            response, r, limit=limit, searched_query=query
        ),
        has_next_page=has_next_page,
    )
