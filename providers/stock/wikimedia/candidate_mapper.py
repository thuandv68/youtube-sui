"""Map MediaWiki API response về candidate chung của Footage Finder."""

from __future__ import annotations

import html
import re
from typing import Any
from urllib.parse import quote

from features.footage.domain.models import SearchInputRow, StockCandidate, new_id
from providers.stock.wikimedia.download_selector import select_wikimedia_download_url


_HTML_TAG_PATTERN = re.compile(r"<[^>]+>")


def map_wikimedia_candidates(
    raw_response: dict[str, Any],
    row: SearchInputRow,
    limit: int = 10,
    searched_query: str | None = None,
) -> list[StockCandidate]:
    if not isinstance(raw_response, dict) or limit <= 0:
        return []
    query = raw_response.get("query")
    pages = query.get("pages") if isinstance(query, dict) else None
    if not isinstance(pages, list):
        return []

    active_query = (searched_query or row.visual_query).strip()
    candidates: list[StockCandidate] = []
    for page in pages:
        candidate = _map_page(page, row, active_query)
        if candidate and select_wikimedia_download_url(candidate):
            candidates.append(candidate)
        if len(candidates) >= limit:
            break
    return candidates


def _map_page(page: object, row: SearchInputRow, searched_query: str) -> StockCandidate | None:
    if not isinstance(page, dict) or page.get("missing") is not None:
        return None
    title = str(page.get("title") or "").strip()
    imageinfo = page.get("imageinfo")
    if not title or not isinstance(imageinfo, list) or not imageinfo or not isinstance(imageinfo[0], dict):
        return None

    info = imageinfo[0]
    mime = str(info.get("mime") or "").strip().lower()
    original_url = str(info.get("url") or "").strip()
    if not mime.startswith("image/") or not original_url:
        return None

    metadata = _extmetadata(info.get("extmetadata"))
    display_title = title.removeprefix("File:").strip() or title
    description = metadata.get("ImageDescription") or metadata.get("ObjectName") or display_title
    artist = metadata.get("Artist") or metadata.get("Credit")
    license_name = metadata.get("LicenseShortName") or metadata.get("UsageTerms")
    license_url = metadata.get("LicenseUrl")
    date = metadata.get("DateTimeOriginal") or metadata.get("DateTime")
    item_url = _commons_file_page_url(title)
    width = _as_int(info.get("width"))
    height = _as_int(info.get("height"))
    size = _as_int(info.get("size"))

    thumbnail_url = str(info.get("thumburl") or original_url).strip()
    asset = {
        "page_id": page.get("pageid"),
        "title": title,
        "page_url": item_url,
        "original_url": original_url,
        "thumbnail_url": thumbnail_url,
        "download_url": thumbnail_url,
        "width": width,
        "height": height,
        "size": size,
        "mime": mime,
        "description": description,
        "artist": artist,
        "license": license_name,
        "license_url": license_url,
        "date": date,
        "credit": metadata.get("Credit"),
        "attribution": metadata.get("Attribution"),
        "extmetadata": metadata,
    }
    return StockCandidate(
        candidate_id=new_id("wikimedia"),
        source_row_id=row.row_id,
        source_row_number=row.row_number,
        beat_id=row.beat_id,
        asset_id=row.asset_id,
        main_idea=row.main_idea,
        visual_query=row.visual_query,
        avoid=row.avoid,
        search_query=searched_query,
        title=display_title,
        item_url=item_url,
        item_type="photos",
        thumbnail_url=thumbnail_url,
        preview_video_url="",
        duration="",
        file_size_mb=round(size / 1024 / 1024, 3) if size else 0.0,
        raw_metadata={
            "source": "wikimedia_api",
            "provider": "wikimedia",
            "wikimedia_asset": asset,
            "detail_metadata": {
                "title": display_title,
                "description": description,
                "duration_seconds": None,
                "artist": artist,
                "license": license_name,
                "license_url": license_url,
                "date": date,
                "dimensions": f"{width}x{height}" if width and height else "",
            },
        },
        provider="wikimedia",
    )


def _extmetadata(value: object) -> dict[str, str]:
    if not isinstance(value, dict):
        return {}
    result: dict[str, str] = {}
    for key, entry in value.items():
        raw = entry.get("value") if isinstance(entry, dict) else entry
        clean = _clean_html(raw)
        if clean:
            result[str(key)] = clean
    return result


def _clean_html(value: object) -> str:
    text = html.unescape(str(value or ""))
    text = _HTML_TAG_PATTERN.sub(" ", text)
    return " ".join(text.split())


def _commons_file_page_url(title: str) -> str:
    normalized = title.replace(" ", "_")
    return f"https://commons.wikimedia.org/wiki/{quote(normalized, safe=':()_,-.') }"


def _as_int(value: object) -> int:
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError):
        return 0
