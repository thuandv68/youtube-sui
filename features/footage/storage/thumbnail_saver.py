"""Tải và lưu thumbnail cho asset đã download, dùng cho asset library.

Độc lập hoàn toàn với dev_scripts/import_asset_library.py (không dùng chung
function/logic) — script import đó là công cụ tạm, tách biệt khỏi workflow
chính theo yêu cầu.
"""

from __future__ import annotations

from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from urllib.request import Request, urlopen


THUMBNAIL_MAX_SIZE = (640, 360)
THUMBNAIL_TIMEOUT_SECONDS = 20
THUMBNAIL_USER_AGENT = "FootageFinderAI/0.1"
THUMBNAIL_SUBDIR = "thumbs"
# Pexels CDN hỗ trợ resize/nén phía server qua query param; xin sẵn size nhỏ
# để đỡ tải nguyên ảnh gốc (ảnh gốc Pexels có thể vài trăm KB-vài MB) rồi mới
# resize ở máy - giảm cả băng thông lẫn thời gian decode.
PEXELS_IMAGE_HOST_SUFFIX = "pexels.com"
PEXELS_RESIZE_PARAMS = {"auto": "compress", "cs": "tinysrgb", "w": "640"}


def save_asset_thumbnail(thumbnail_url: str, asset_path: Path) -> Path | None:
    """Tải `thumbnail_url` và lưu vào `<thư mục chứa asset>/thumbs/<tên asset>.jpg`.

    Trả về path file thumbnail đã lưu, hoặc None nếu thiếu URL/tải hoặc lưu thất bại
    (không raise để không làm hỏng luồng download chính).
    """
    clean_url = str(thumbnail_url or "").strip()
    if not clean_url:
        return None

    data = _download_bytes(_maybe_downsize_pexels_url(clean_url))
    if not data:
        return None
    return _save_thumbnail_bytes(data, asset_path)


def _maybe_downsize_pexels_url(url: str) -> str:
    """Thêm param resize nếu là ảnh Pexels; giữ nguyên URL cho provider khác."""
    parts = urlsplit(url)
    if not parts.netloc.lower().endswith(PEXELS_IMAGE_HOST_SUFFIX):
        return url
    query = dict(parse_qsl(parts.query))
    query.update(PEXELS_RESIZE_PARAMS)
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), parts.fragment))


def _download_bytes(url: str) -> bytes:
    request = Request(url, headers={"User-Agent": THUMBNAIL_USER_AGENT})
    try:
        with urlopen(request, timeout=THUMBNAIL_TIMEOUT_SECONDS) as response:
            return response.read()
    except (HTTPError, URLError, TimeoutError, OSError):
        return b""


def _save_thumbnail_bytes(data: bytes, asset_path: Path) -> Path | None:
    thumb_dir = asset_path.parent / THUMBNAIL_SUBDIR
    thumb_path = thumb_dir / f"{asset_path.stem}.jpg"

    resized_path = _save_resized_with_pillow(data, thumb_dir, thumb_path)
    if resized_path:
        return resized_path
    return _save_raw_if_image(data, thumb_dir, thumb_path)


def _save_resized_with_pillow(data: bytes, thumb_dir: Path, thumb_path: Path) -> Path | None:
    try:
        from io import BytesIO

        from PIL import Image
    except Exception:
        return None

    try:
        with Image.open(BytesIO(data)) as image:
            image.load()
            if image.mode != "RGB":
                image = image.convert("RGB")
            image.thumbnail(THUMBNAIL_MAX_SIZE, Image.Resampling.LANCZOS)
            thumb_dir.mkdir(parents=True, exist_ok=True)
            image.save(thumb_path, "JPEG", quality=88, optimize=True)
    except Exception:
        return None
    return thumb_path


def _save_raw_if_image(data: bytes, thumb_dir: Path, thumb_path: Path) -> Path | None:
    if not _looks_like_image(data):
        return None
    try:
        thumb_dir.mkdir(parents=True, exist_ok=True)
        thumb_path.write_bytes(data)
    except OSError:
        return None
    return thumb_path


def _looks_like_image(data: bytes) -> bool:
    return (
        data.startswith(b"\xff\xd8")
        or data.startswith(b"\x89PNG\r\n\x1a\n")
        or (data.startswith(b"RIFF") and data[8:12] == b"WEBP")
    )
