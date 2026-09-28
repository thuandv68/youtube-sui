"""HTTP client cho Pixabay API."""

from __future__ import annotations

import json
import threading
import time
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from providers.stock.pixabay.query_builder import clamp_query_length


PIXABAY_PHOTO_SEARCH_URL = "https://pixabay.com/api/"
PIXABAY_VIDEO_SEARCH_URL = "https://pixabay.com/api/videos/"
PIXABAY_DEFAULT_TIMEOUT_SECONDS = 25
# Pixabay cho 100 request/60s, nhưng Cloudflare trước nó chặn theo burst chứ không
# chỉ theo hạn mức. Giãn tối thiểu giữa 2 request để không bị coi là bot.
PIXABAY_MIN_REQUEST_INTERVAL_SECONDS = 1.2
_throttle_lock = threading.Lock()
_last_request_at = 0.0
PIXABAY_MIN_PER_PAGE = 3
PIXABAY_MAX_PER_PAGE = 200


class PixabayApiError(RuntimeError):
    """Lỗi khi gọi Pixabay API."""


# Gọi API search ảnh Pixabay.
def search_pixabay_photos(
    query: str,
    per_page: int,
    page: int,
    api_key: str,
    timeout_seconds: int = PIXABAY_DEFAULT_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    params = {
        "q": clamp_query_length(query),
        "image_type": "photo",
        "orientation": "horizontal",
        "min_width": 1920,
        "min_height": 1080,
        "safesearch": "true",
        "per_page": _clamp_per_page(per_page),
        "page": max(1, int(page or 1)),
    }
    return _request_json(PIXABAY_PHOTO_SEARCH_URL, params, api_key, timeout_seconds)


# Gọi API search video Pixabay.
# Pixabay không có param orientation cho video -> lọc landscape ở candidate_mapper.
def search_pixabay_videos(
    query: str,
    per_page: int,
    page: int,
    api_key: str,
    timeout_seconds: int = PIXABAY_DEFAULT_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    params = {
        "q": clamp_query_length(query),
        "video_type": "film",
        "min_width": 1920,
        "min_height": 1080,
        "safesearch": "true",
        "per_page": _clamp_per_page(per_page),
        "page": max(1, int(page or 1)),
    }
    return _request_json(PIXABAY_VIDEO_SEARCH_URL, params, api_key, timeout_seconds)


# Đọc JSON từ Pixabay và giữ metadata rate limit nếu có.
def _request_json(url: str, params: dict[str, object], api_key: str, timeout_seconds: int) -> dict[str, Any]:
    clean_key = str(api_key or "").strip()
    if not clean_key:
        raise PixabayApiError("Thiếu Pixabay API key")

    request_params = {"key": clean_key, **params}
    request_url = f"{url}?{urlencode(request_params)}"
    request = Request(request_url, headers={"User-Agent": "FootageFinderAI/0.1"})
    _wait_for_request_slot()
    try:
        with urlopen(request, timeout=timeout_seconds) as response:
            payload = json.loads(response.read().decode("utf-8"))
            if not isinstance(payload, dict):
                raise PixabayApiError("Pixabay API trả về dữ liệu không hợp lệ")
            payload["_pixabay_rate_limit"] = {
                "limit": response.headers.get("X-RateLimit-Limit", ""),
                "remaining": response.headers.get("X-RateLimit-Remaining", ""),
                "reset": response.headers.get("X-RateLimit-Reset", ""),
            }
            return payload
    except HTTPError as exc:
        raise PixabayApiError(_http_error_message(exc)) from exc
    except (URLError, TimeoutError, json.JSONDecodeError) as exc:
        raise PixabayApiError(f"Không gọi được Pixabay API: {exc}") from exc


# Chờ đủ khoảng cách tối thiểu so với request Pixabay gần nhất.
def _wait_for_request_slot() -> None:
    global _last_request_at
    with _throttle_lock:
        waited = time.monotonic() - _last_request_at
        if waited < PIXABAY_MIN_REQUEST_INTERVAL_SECONDS:
            time.sleep(PIXABAY_MIN_REQUEST_INTERVAL_SECONDS - waited)
        _last_request_at = time.monotonic()


# Rút gọn lỗi HTTP: Cloudflare trả nguyên trang HTML, đổ hết vào log rất khó đọc.
def _http_error_message(exc: HTTPError) -> str:
    try:
        detail = exc.read().decode("utf-8", errors="replace")
    except Exception:
        detail = ""
    if exc.code == 429:
        return (
            "Pixabay API lỗi HTTP 429: bị chặn do gửi quá nhiều request "
            "(Cloudflare của Pixabay), cần chờ vài phút rồi chạy lại."
        )
    if "<html" in detail.lower():
        return f"Pixabay API lỗi HTTP {exc.code}: máy chủ trả về trang HTML thay vì JSON."
    return f"Pixabay API lỗi HTTP {exc.code}: {detail.strip()[:200]}"


# Giới hạn per_page theo API Pixabay (3-200).
def _clamp_per_page(value: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        number = 20
    return max(PIXABAY_MIN_PER_PAGE, min(PIXABAY_MAX_PER_PAGE, number))
