"""Map response DVIDS đã hydrate về StockCandidate dùng chung."""

from __future__ import annotations

from typing import Any

from features.footage.domain.media_filters import duration_in_range
from features.footage.domain.models import SearchInputRow, StockCandidate, new_id
from providers.stock.dvids.download_selector import select_dvids_download_url


def map_dvids_candidates(
    raw_response: dict[str, Any],
    row: SearchInputRow,
    limit: int = 10,
    searched_query: str | None = None,
    check_duration: bool = True,
) -> list[StockCandidate]:
    results = raw_response.get("results") if isinstance(raw_response, dict) else None
    if not isinstance(results, list) or limit <= 0:
        return []
    active_query = (searched_query or row.visual_query).strip()
    candidates: list[StockCandidate] = []
    for summary in results:
        if not isinstance(summary, dict):
            continue
        detail = summary.get("_asset_detail")
        asset = detail if isinstance(detail, dict) and detail else summary
        candidate = _map_asset(asset, summary, row, active_query)
        if not candidate or not select_dvids_download_url(candidate):
            continue
        if check_duration and candidate.item_type == "stock-video" and not duration_in_range(
            asset.get("duration"), row.min_media_length, row.max_media_length
        ):
            continue
        candidates.append(candidate)
        if len(candidates) >= limit:
            break
    return candidates


def _map_asset(
    asset: dict[str, Any], summary: dict[str, Any], row: SearchInputRow, searched_query: str
) -> StockCandidate | None:
    asset_id = str(asset.get("id") or summary.get("id") or "").strip()
    item_url = str(asset.get("url") or summary.get("url") or "").strip()
    title = str(asset.get("title") or summary.get("title") or "").strip()
    if not asset_id or not item_url or not title:
        return None
    media_type = str(asset.get("type") or summary.get("type") or "").lower()
    item_type = "photos" if media_type == "image" or asset_id.startswith("image:") else "stock-video"
    thumbnail = asset.get("thumbnail") or summary.get("thumbnail")
    if isinstance(thumbnail, dict):
        thumbnail = thumbnail.get("url")
    credit = _format_credit(asset.get("credit") or summary.get("credit"))
    location = asset.get("location") if isinstance(asset.get("location"), dict) else {}
    dimensions = asset.get("dimensions") if isinstance(asset.get("dimensions"), dict) else {}
    description = str(asset.get("description") or summary.get("short_description") or "").strip()
    download_size = _selected_file_size(asset, item_type)
    return StockCandidate(
        candidate_id=new_id("dvids"),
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
        item_type=item_type,
        thumbnail_url=str(thumbnail or "").strip(),
        duration=str(asset.get("duration") or ""),
        file_size_mb=round(download_size / 1024 / 1024, 3) if download_size else 0.0,
        raw_metadata={
            "source": "dvids_api",
            "provider": "dvids",
            "dvids_asset": asset,
            "detail_metadata": {
                "title": title,
                "description": description,
                "duration_seconds": asset.get("duration"),
                "credit": credit,
                "unit": asset.get("unit_name") or summary.get("unit_name"),
                "branch": asset.get("branch") or summary.get("branch"),
                "virin": asset.get("virin"),
                "date": asset.get("date") or summary.get("date"),
                "location": ", ".join(str(location.get(k) or "").strip() for k in ("city", "state", "country") if location.get(k)),
                "dimensions": f"{dimensions.get('width')}x{dimensions.get('height')}" if dimensions.get("width") and dimensions.get("height") else "",
                "license": "U.S. Government work / verify restrictions on asset page",
                "license_url": "https://www.dvidshub.net/about/copyright",
            },
        },
        provider="dvids",
    )


def _format_credit(value: object) -> str:
    if isinstance(value, str):
        return value.strip()
    if not isinstance(value, list):
        return ""
    names = []
    for entry in value:
        if isinstance(entry, dict):
            names.append(" ".join(x for x in (str(entry.get("rank") or "").strip(), str(entry.get("name") or "").strip()) if x))
    return ", ".join(filter(None, names))


def _selected_file_size(asset: dict[str, Any], item_type: str) -> int:
    if item_type != "stock-video":
        return 0
    from providers.stock.dvids.download_selector import _select_video_file

    selected = _select_video_file(asset.get("files"))
    try:
        return max(0, int(selected.get("size") or 0))
    except (TypeError, ValueError):
        return 0
