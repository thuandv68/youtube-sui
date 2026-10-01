"""HTTP client cho API Pexels."""

from __future__ import annotations

import json
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from providers.stock.pexels.key_pool import PexelsKeyPool
from providers.stock.shared.api_keys import mask_key


PEXELS_PHOTO_SEARCH_URL = "https://api.pexels.com/v1/search"
PEXELS_VIDEO_SEARCH_URL = "https://api.pexels.com/v1/videos/search"
PEXELS_DEFAULT_TIMEOUT_SECONDS = 25
PEXELS_MAX_PER_PAGE = 80


class PexelsApiError(RuntimeError):
    """Lỗi khi gọi Pexels API."""


# Gọi API search video Pexels.
def search_pexels_videos(
    query: str,
    per_page: int,
    page: int,
    api_keys: object,
    timeout_seconds: int = PEXELS_DEFAULT_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    params = {
        "query": query,
        "orientation": "landscape",
        "size": "medium",
        "per_page": _clamp_per_page(per_page),
        "page": max(1, int(page or 1)),
    }
    return _request_json(PEXELS_VIDEO_SEARCH_URL, params, api_keys, timeout_seconds)


# Gọi API search ảnh Pexels.
def search_pexels_photos(
    query: str,
    per_page: int,
    page: int,
    api_keys: object,
    timeout_seconds: int = PEXELS_DEFAULT_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    params = {
        "query": query,
        "orientation": "landscape",
        "per_page": _clamp_per_page(per_page),
        "page": max(1, int(page or 1)),
    }
    return _request_json(PEXELS_PHOTO_SEARCH_URL, params, api_keys, timeout_seconds)


# Gọi Pexels lần lượt theo từng key còn hạn mức, hết key mới báo lỗi.
def _request_json(url: str, params: dict[str, object], api_keys: object, timeout_seconds: int) -> dict[str, Any]:
    pool = api_keys if isinstance(api_keys, PexelsKeyPool) else PexelsKeyPool.from_settings_value(api_keys)
    if not pool.keys:
        raise PexelsApiError("Thiếu Pexels API key")

    usable_keys = pool.available_keys()
    if not usable_keys:
        raise PexelsApiError(
            f"Toàn bộ {len(pool.keys)} Pexels API key đều đã chạm hạn mức "
            f"(giờ hoặc tháng), chờ tới lúc được cấp lại."
        )

    last_error: Exception | None = None
    for index, key in enumerate(usable_keys):
        pool.record_request(key)
        try:
            payload = _request_with_key(url, params, key, timeout_seconds)
        except _RateLimited as exc:
            pool.mark_rate_limited(key, exc.reset_at)
            last_error = exc
            continue

        rate_limit = payload.get("_pexels_rate_limit", {})
        pool.record_usage(key, rate_limit.get("remaining"), rate_limit.get("limit"), rate_limit.get("reset"))
        payload["_pexels_key"] = mask_key(key)
        payload["_pexels_key_index"] = index
        return payload

    raise PexelsApiError(
        f"Đã thử hết {len(usable_keys)} Pexels API key, key nào cũng bị giới hạn: {last_error}"
    )


class _RateLimited(RuntimeError):
    """Key hiện tại bị 429 (trần giờ hoặc hết hạn mức tháng) - chuyển sang key kế tiếp."""

    def __init__(self, message: str, reset_at: object = 0) -> None:
        super().__init__(message)
        self.reset_at = reset_at


# Gọi 1 request bằng đúng 1 key, kèm metadata quota đọc từ header.
def _request_with_key(url: str, params: dict[str, object], api_key: str, timeout_seconds: int) -> dict[str, Any]:
    request_url = f"{url}?{urlencode(params)}"
    request = Request(request_url, headers={"Authorization": api_key, "User-Agent": "FootageFinderAI/0.1"})
    try:
        with urlopen(request, timeout=timeout_seconds) as response:
            payload = json.loads(response.read().decode("utf-8"))
            if not isinstance(payload, dict):
                raise PexelsApiError("Pexels API trả về dữ liệu không hợp lệ")
            payload["_pexels_rate_limit"] = {
                "limit": response.headers.get("X-Ratelimit-Limit", ""),
                "remaining": response.headers.get("X-Ratelimit-Remaining", ""),
                "reset": response.headers.get("X-Ratelimit-Reset", ""),
            }
            return payload
    except HTTPError as exc:
        if exc.code == 429:
            raise _RateLimited(
                f"{mask_key(api_key)} bị giới hạn (429)",
                exc.headers.get("X-Ratelimit-Reset", 0) if exc.headers else 0,
            ) from exc
        detail = exc.read().decode("utf-8", errors="replace")[:300]
        raise PexelsApiError(f"Pexels API lỗi HTTP {exc.code}: {detail}") from exc
    except (URLError, TimeoutError, json.JSONDecodeError) as exc:
        raise PexelsApiError(f"Không gọi được Pexels API: {exc}") from exc


# Giới hạn per_page theo API Pexels.
def _clamp_per_page(value: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        number = 15
    return max(1, min(PEXELS_MAX_PER_PAGE, number))
