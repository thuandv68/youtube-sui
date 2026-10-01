"""Helper thuần cho pipeline download: đọc thông tin QWebEngineDownloadRequest, đặt tên, format tiến trình.

Tách khỏi `download_runner.py` vì nhóm này không đụng tới state của runner — dễ test riêng.
Các hàm đọc `download` dùng `getattr` thay vì gọi thẳng API Qt để không phụ thuộc cứng
vào một phiên bản QtWebEngine cụ thể (và để test được bằng object giả).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from features.footage.domain.models import StockCandidate
from infrastructure.downloads.accelerated_downloader import AcceleratedDownloadProgress


ENVATO_BASE_URL = "https://app.envato.com"

# URL ảnh Pixabay có thể từ chối khi một IP mở dồn dập nhiều kết nối song song.
SINGLE_CONNECTION_HOSTS = frozenset({"pixabay.com", "www.pixabay.com"})


def requires_single_connection(url: str) -> bool:
    """Host này có chặn tải nhiều kết nối song song không."""
    return urlsplit(str(url or "")).netloc.lower() in SINGLE_CONNECTION_HOSTS


# --- Kết quả JavaScript / Qt download object ---


def parse_json_result(raw_result: object) -> dict[str, Any]:
    """Kết quả runJavaScript có thể là dict hoặc chuỗi JSON tuỳ phiên bản Qt."""
    if isinstance(raw_result, str):
        try:
            parsed = json.loads(raw_result)
            return parsed if isinstance(parsed, dict) else {}
        except json.JSONDecodeError:
            return {}
    return raw_result if isinstance(raw_result, dict) else {}


def float_from_result(value: object) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def read_download_url(download: object) -> str:
    """Đọc URL từ QWebEngineDownloadRequest.

    Tên có tiền tố `read_` để không trùng biến local `download_url` (vốn giữ chuỗi URL)
    ở `download_runner.py` - trùng tên sẽ gây UnboundLocalError rất khó thấy.
    """
    member = getattr(download, "url", None)
    if callable(member):
        value = member()
        to_string = getattr(value, "toString", None)
        if callable(to_string):
            return str(to_string() or "").strip()
        return str(value or "").strip()
    return ""


def download_original_filename(download: object) -> str:
    for name in ("suggestedFileName", "downloadFileName"):
        member = getattr(download, name, None)
        if callable(member):
            value = str(member() or "").strip()
            if value:
                return value
    return "download.mp4"


def set_download_path(download: object, output_dir: Path, filename: str) -> None:
    set_dir = getattr(download, "setDownloadDirectory", None)
    if callable(set_dir):
        set_dir(str(output_dir))
    set_name = getattr(download, "setDownloadFileName", None)
    if callable(set_name):
        set_name(filename)


def download_is_finished(download: object) -> bool:
    member = getattr(download, "isFinished", None)
    if callable(member):
        return bool(member())
    return False


def download_state_name(download: object) -> str:
    member = getattr(download, "state", None)
    if callable(member):
        state = member()
        return getattr(state, "name", str(getattr(state, "value", state)))
    return "-"


# --- URL / tên file ---


def filename_from_url(url: str, item_type: str) -> str:
    """Lấy tên file từ direct URL; nếu URL không có phần tên file thì đặt tên mặc định theo loại asset."""
    path_name = Path(urlsplit(str(url or "")).path).name.strip()
    if path_name and "." in path_name:
        return path_name
    suffix = ".jpg" if item_type == "photos" else ".mp4"
    return f"stock_asset{suffix}"


def candidate_detail_url(candidate: StockCandidate) -> str:
    """Chuẩn hóa URL detail của candidate để download."""
    url = (candidate.item_url or "").strip()
    parts = urlsplit(url)
    if parts.scheme in {"http", "https"} and parts.netloc:
        return url
    if url.startswith("/"):
        return f"{ENVATO_BASE_URL}{url}"
    return f"{ENVATO_BASE_URL}/{url}"


# --- Format tiến trình hiển thị trên queue ---


def format_progress_status(progress: AcceleratedDownloadProgress) -> str:
    speed = format_mbps(progress.speed_bytes_per_second)
    if progress.percent > 0 and progress.downloaded_bytes > 0 and progress.total_bytes > 0:
        return (
            f"{progress.percent}% "
            f"({format_mb(progress.downloaded_bytes)}/{format_mb(progress.total_bytes)}) - {speed}"
        )
    if progress.downloaded_bytes > 0:
        return f"{format_mb(progress.downloaded_bytes)} - {speed}"
    return ""


def format_mb(value: float) -> str:
    mb = max(0.0, float(value) / (1024 * 1024))
    if mb >= 10:
        return f"{mb:.0f}MB"
    return f"{mb:.1f}MB"


def format_mbps(value: float) -> str:
    mbps = max(0.0, float(value) / (1024 * 1024))
    if mbps >= 10:
        return f"{mbps:.0f}MB/s"
    return f"{mbps:.1f}MB/s"
