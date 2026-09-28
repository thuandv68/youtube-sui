"""Vòng lặp search phân trang dùng chung cho provider API.

Pexels và Pixabay có cùng luồng: gom candidate qua nhiều trang cho tới khi đủ
`target_count`, ưu tiên đọc cache trước khi gọi API. Chỉ khác nhau ở hàm gọi API,
hàm map candidate và cách nhận biết còn trang tiếp theo.
"""

from __future__ import annotations

from typing import Callable

from features.footage.domain.models import StockCandidate, SearchInputRow
from providers.stock.shared.cache import ApiResponseCache, build_cache_key


MAX_PAGES_PER_ROW = 3
MAX_TARGET_COUNT = 80

BuildQuery = Callable[[str], str]
FetchPage = Callable[[str, int, int], dict]
MapCandidates = Callable[[dict, SearchInputRow, int, str], list[StockCandidate]]
HasNextPage = Callable[[dict, int], bool]


def search_paged_assets(
    row: SearchInputRow,
    target_count: int,
    provider_name: str,
    cache: ApiResponseCache,
    fetch_page: FetchPage,
    map_candidates: MapCandidates,
    has_next_page: HasNextPage,
    max_pages: int = MAX_PAGES_PER_ROW,
    build_query: BuildQuery | None = None,
) -> list[StockCandidate]:
    """Gom candidate cho 1 row CSV qua tối đa `max_pages` trang, ưu tiên cache.

    `build_query` cho provider tự chuyển `visual_query` sang dạng API của mình chấp nhận
    (ví dụ Pixabay giới hạn 100 ký tự); mặc định dùng nguyên `visual_query`.
    """
    query = row.visual_query.strip()
    if build_query is not None:
        query = build_query(query)
    if not query:
        return []

    per_page = max(1, min(MAX_TARGET_COUNT, int(target_count or 10)))
    candidates: list[StockCandidate] = []
    for page in range(1, max_pages + 1):
        response = _search_page(row, query, per_page, page, provider_name, cache, fetch_page)
        candidates.extend(
            map_candidates(response, row, per_page - len(candidates), query)
        )
        if len(candidates) >= per_page or not has_next_page(response, per_page):
            break
    return candidates[:per_page]


def _search_page(
    row: SearchInputRow,
    query: str,
    per_page: int,
    page: int,
    provider_name: str,
    cache: ApiResponseCache,
    fetch_page: FetchPage,
) -> dict:
    """Đọc cache trước, chỉ gọi API khi cache miss rồi lưu lại kết quả."""
    cache_key = build_cache_key(provider_name, row.item_type, query, per_page, page)
    cached = cache.get(cache_key)
    if cached is not None:
        return cached

    response = fetch_page(query, per_page, page)
    cache.save(cache_key, response)
    return response


def resolve_target_count(settings_value: int, target_count: int | None) -> int:
    """Chốt số candidate cần gom cho 1 row (ưu tiên tham số truyền vào)."""
    requested = settings_value if target_count is None else target_count
    return max(1, min(MAX_TARGET_COUNT, int(requested or 10)))
