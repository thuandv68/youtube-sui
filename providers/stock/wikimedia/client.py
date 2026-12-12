"""HTTP client cho Wikimedia Commons MediaWiki API."""

from __future__ import annotations

import json
import random
import re
import time
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from providers.stock.wikimedia.throttle import WIKIMEDIA_REQUEST_LOCK


WIKIMEDIA_API_URL = "https://commons.wikimedia.org/w/api.php"
WIKIMEDIA_DEFAULT_TIMEOUT_SECONDS = 30
WIKIMEDIA_MAX_PER_PAGE = 50
WIKIMEDIA_DOWNLOAD_WIDTH = 1920
WIKIMEDIA_API_DELAY_MIN_SECONDS = 1.0
WIKIMEDIA_API_DELAY_MAX_SECONDS = 3.0
WIKIMEDIA_API_MAX_ATTEMPTS = 3
USER_AGENT = "YouTubeSuite/0.1 (local desktop media workflow)"

_FILE_QUERY_PATTERN = re.compile(
    r"^(?:wikimedia\s+commons\s+)?(file\s*:\s*.+?)(?:\s+[—–]\s+.*)?$",
    re.IGNORECASE,
)


class WikimediaApiError(RuntimeError):
    """Lỗi khi gọi Wikimedia Commons API."""


def search_wikimedia_images(
    query: str,
    per_page: int,
    page: int,
    timeout_seconds: int = WIKIMEDIA_DEFAULT_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    """Tìm ảnh Commons hoặc lấy đúng một `File:...` khi query chứa tên file chính xác."""
    clean_query = str(query or "").strip()
    if not clean_query:
        return {"query": {"pages": []}}

    params: dict[str, object] = {
        "action": "query",
        "format": "json",
        "formatversion": 2,
        "prop": "imageinfo",
        "iiprop": "url|size|mime|extmetadata",
        # Wikimedia khuyến nghị dùng thumbnail đã scale thay vì tải dồn file gốc rất lớn.
        # 1920px đủ cho timeline Full HD và giảm mạnh nguy cơ bị HTTP 429.
        "iiurlwidth": WIKIMEDIA_DOWNLOAD_WIDTH,
        "origin": "*",
    }
    exact_title = extract_exact_file_title(clean_query)
    if exact_title:
        if max(1, int(page or 1)) > 1:
            return {"query": {"pages": []}}
        params["titles"] = exact_title
    else:
        limit = _clamp_per_page(per_page)
        params.update(
            {
                "generator": "search",
                "gsrsearch": _clean_search_query(clean_query),
                "gsrnamespace": 6,
                "gsrlimit": limit,
                "gsroffset": (max(1, int(page or 1)) - 1) * limit,
            }
        )
    return _request_json(params, timeout_seconds)


def extract_exact_file_title(query: str) -> str:
    """Rút `File:Tên ảnh.ext` từ query beatmap; trả rỗng với search query thông thường."""
    match = _FILE_QUERY_PATTERN.match(str(query or "").strip())
    if not match:
        return ""
    title = re.sub(r"^file\s*:\s*", "", match.group(1), flags=re.IGNORECASE).strip()
    return f"File:{title}" if title else ""


def _clean_search_query(query: str) -> str:
    return re.sub(r"^wikimedia\s+commons\s+", "", query, flags=re.IGNORECASE).strip()


def _request_json(params: dict[str, object], timeout_seconds: int) -> dict[str, Any]:
    request_url = f"{WIKIMEDIA_API_URL}?{urlencode(params)}"
    request = Request(request_url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    # Các worker search có thể nối tiếp rất nhanh, nhất là query chính xác
    # `Wikimedia Commons File:`. Giữ lock cả request lẫn cooldown để request
    # kế tiếp không thể bắt đầu trước khi lượt hiện tại nghỉ đủ 1–3 giây.
    with WIKIMEDIA_REQUEST_LOCK:
        payload = _request_json_with_retries(request, timeout_seconds)

    if not isinstance(payload, dict):
        raise WikimediaApiError("Wikimedia API trả về dữ liệu không hợp lệ")
    api_error = payload.get("error")
    if isinstance(api_error, dict):
        raise WikimediaApiError(str(api_error.get("info") or api_error.get("code") or "Lỗi không xác định"))
    return payload


def _request_json_with_retries(request: Request, timeout_seconds: int) -> dict[str, Any]:
    """Retry HTTP 429 trong khi giữ lock để worker khác không request chồng lên backoff."""
    for attempt in range(1, WIKIMEDIA_API_MAX_ATTEMPTS + 1):
        try:
            with urlopen(request, timeout=timeout_seconds) as response:
                payload = json.loads(response.read().decode("utf-8"))
        except HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")[:300]
            if exc.code != 429 or attempt >= WIKIMEDIA_API_MAX_ATTEMPTS:
                raise WikimediaApiError(f"Wikimedia API lỗi HTTP {exc.code}: {detail}") from exc
            time.sleep(_retry_after_seconds(exc, attempt))
            continue
        except (URLError, TimeoutError, json.JSONDecodeError) as exc:
            raise WikimediaApiError(f"Không gọi được Wikimedia API: {exc}") from exc
        finally:
            time.sleep(random.uniform(WIKIMEDIA_API_DELAY_MIN_SECONDS, WIKIMEDIA_API_DELAY_MAX_SECONDS))
        return payload
    raise WikimediaApiError("Wikimedia API lỗi HTTP 429 sau nhiều lần thử")


def _retry_after_seconds(exc: HTTPError, attempt: int) -> float:
    raw = exc.headers.get("Retry-After", "") if exc.headers else ""
    try:
        retry_after = float(raw)
    except (TypeError, ValueError):
        retry_after = 0.0
    return max(retry_after, float(5 * attempt))


def _clamp_per_page(value: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        number = 10
    return max(1, min(WIKIMEDIA_MAX_PER_PAGE, number))
