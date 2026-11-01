"""HTTP client cho Search API và Asset API chính thức của DVIDS."""

from __future__ import annotations

import json
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


DVIDS_API_BASE_URL = "https://api.dvidshub.net"
DVIDS_DEFAULT_TIMEOUT_SECONDS = 30
DVIDS_MAX_PER_PAGE = 50
USER_AGENT = "YouTubeSuite/0.1 (DVIDS media search)"


def search_dvids_media(
    query: str,
    per_page: int,
    page: int,
    api_key: str,
    media_type: str,
    timeout_seconds: int = DVIDS_DEFAULT_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    """Tìm media DVIDS. ``media_type`` phải là ``image`` hoặc ``video``."""
    clean_type = str(media_type or "").strip().lower()
    if clean_type not in {"image", "video"}:
        raise ValueError("DVIDS chỉ hỗ trợ media_type=image hoặc video")
    params = {
        "q": str(query or "").strip(),
        "type": clean_type,
        "max_results": max(1, min(DVIDS_MAX_PER_PAGE, int(per_page or 10))),
        "page": max(1, int(page or 1)),
        "thumb_width": 640,
        "thumb_quality": 90,
        "short_description_length": 300,
        "sort": "score",
        "api_key": _require_api_key(api_key),
    }
    return _request_json("/search", params, timeout_seconds)


def get_dvids_asset(
    asset_id: str,
    api_key: str,
    timeout_seconds: int = DVIDS_DEFAULT_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    """Lấy metadata đầy đủ, gồm ảnh gốc hoặc danh sách MP4."""
    params = {
        "id": str(asset_id or "").strip(),
        "thumb_width": 640,
        "thumb_quality": 90,
        "api_key": _require_api_key(api_key),
    }
    payload = _request_json("/asset", params, timeout_seconds)
    result = payload.get("results") if isinstance(payload, dict) else None
    return result if isinstance(result, dict) else {}


def _request_json(path: str, params: dict[str, object], timeout_seconds: int) -> dict[str, Any]:
    url = f"{DVIDS_API_BASE_URL}{path}?{urlencode(params)}"
    request = Request(url, headers={"Accept": "application/json", "User-Agent": USER_AGENT})
    try:
        with urlopen(request, timeout=timeout_seconds) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except HTTPError as exc:
        detail = _http_error_detail(exc)
        if exc.code == 403:
            raise RuntimeError(f"DVIDS từ chối API key (403). {detail}".strip()) from exc
        raise RuntimeError(f"DVIDS API lỗi HTTP {exc.code}. {detail}".strip()) from exc
    except (URLError, TimeoutError) as exc:
        raise RuntimeError(f"Không kết nối được DVIDS API: {exc}") from exc
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise RuntimeError("DVIDS API trả về dữ liệu JSON không hợp lệ") from exc
    if not isinstance(payload, dict):
        raise RuntimeError("DVIDS API trả về dữ liệu không đúng định dạng")
    errors = payload.get("errors")
    if errors:
        raise RuntimeError(f"DVIDS API báo lỗi: {errors}")
    return payload


def _require_api_key(value: object) -> str:
    key = str(value or "").strip()
    if not key:
        raise ValueError("Thiếu DVIDS API key. Hãy nhập key trong Cài đặt > Nguồn tìm kiếm.")
    return key


def _http_error_detail(exc: HTTPError) -> str:
    try:
        body = exc.read().decode("utf-8", errors="replace")
        payload = json.loads(body)
        return str(payload.get("errors") or payload.get("error") or "").strip()
    except Exception:
        return ""
