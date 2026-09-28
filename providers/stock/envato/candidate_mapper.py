"""Parser candidate từ dữ liệu raw extract trên Envato."""

from __future__ import annotations

from typing import Any

from features.footage.domain.models import StockCandidate, SearchInputRow, new_id


def parse_candidates(
    raw_results: Any,
    source_row: SearchInputRow,
    limit: int = 10,
    searched_query: str | None = None,
) -> list[StockCandidate]:
    """Chuyển danh sách kết quả JavaScript thành nhiều StockCandidate."""
    if limit <= 0 or not isinstance(raw_results, list) or not raw_results:
        return []

    candidates: list[StockCandidate] = []
    seen: set[str] = set()
    active_query = (searched_query or source_row.visual_query).strip()

    for raw in raw_results:
        if not isinstance(raw, dict):
            continue

        item_url = str(raw.get("item_url") or "").strip()
        if not item_url:
            continue

        debug = raw.get("debug") if isinstance(raw.get("debug"), dict) else {}
        dedupe_key = str(debug.get("item_id") or item_url).strip()
        if dedupe_key in seen:
            continue
        seen.add(dedupe_key)

        title = str(raw.get("title") or "").strip() or source_row.visual_query
        candidates.append(
            StockCandidate(
                candidate_id=new_id("cand"),
                source_row_id=source_row.row_id,
                source_row_number=source_row.row_number,
                beat_id=source_row.beat_id,
                asset_id=source_row.asset_id,
                main_idea=source_row.main_idea,
                visual_query=source_row.visual_query,
                avoid=source_row.avoid,
                search_query=active_query,
                title=title,
                item_url=item_url,
                item_type=source_row.item_type,
                thumbnail_url=str(raw.get("thumbnail_url") or "").strip(),
                preview_video_url=str(raw.get("preview_video_url") or "").strip(),
                duration=str(raw.get("duration") or "").strip(),
                raw_metadata=raw,
            )
        )

        if len(candidates) >= limit:
            break

    return candidates
