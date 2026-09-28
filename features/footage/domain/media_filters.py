"""Filter dùng chung cho provider API (Pexels, Pixabay, ...)."""

from __future__ import annotations

from urllib.request import Request, urlopen


VIDEO_RATIO_MIN = 1.70
VIDEO_RATIO_MAX = 1.85


# Kiểm tra gần đúng tỷ lệ 16:9.
def is_landscape_16_9(width: object, height: object) -> bool:
    try:
        w = float(width)
        h = float(height)
    except (TypeError, ValueError):
        return False
    if w <= 0 or h <= 0 or w < h:
        return False
    ratio = w / h
    return VIDEO_RATIO_MIN <= ratio <= VIDEO_RATIO_MAX


# Kiểm tra duration theo min/max trong CSV.
def duration_in_range(duration: object, min_seconds: object = "", max_seconds: object = "") -> bool:
    seconds = _to_float(duration)
    if seconds is None:
        return True
    min_value = _to_float(min_seconds)
    max_value = _to_float(max_seconds)
    if min_value is not None and seconds < min_value:
        return False
    if max_value is not None and seconds > max_value:
        return False
    return True


# Đọc dung lượng từ Content-Length trước khi tải.
def check_remote_file_size(url: str, timeout_seconds: int = 20) -> float | None:
    clean_url = str(url or "").strip()
    if not clean_url:
        return None
    request = Request(clean_url, method="HEAD", headers={"User-Agent": "FootageFinderAI/0.1"})
    with urlopen(request, timeout=timeout_seconds) as response:
        length = response.headers.get("Content-Length")
    if not length:
        return None
    try:
        return round(int(length) / 1024 / 1024, 3)
    except ValueError:
        return None


# Chuyển số an toàn.
def _to_float(value: object) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None
