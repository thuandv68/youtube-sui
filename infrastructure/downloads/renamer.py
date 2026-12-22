"""Quy tắc đặt tên file footage đã download."""

from __future__ import annotations

import re
from pathlib import Path


_SAFE_NAME_PATTERN = re.compile(r"[^A-Za-z0-9._ -]+")
_SPACE_PATTERN = re.compile(r"\s+")

TITLE_MAX_LENGTH = 20


def build_download_filename(beat_id: str, original_filename: str, output_dir: Path) -> str:
    """Tạo tên file `{beat_id}-{tiêu đề rút gọn tối đa 20 ký tự}` và tránh trùng tên."""
    beat = sanitize_filename_part(beat_id or "NO_BEAT")
    original = sanitize_original_filename(original_filename, max_length=TITLE_MAX_LENGTH)
    candidate = f"{beat}-{original}"
    return unique_filename(output_dir, candidate)


def sanitize_original_filename(filename: str, max_length: int = 160) -> str:
    """Chuẩn hóa tên file gốc, giữ extension nếu có, giới hạn độ dài phần tên."""
    raw = Path(filename or "download.mp4").name.strip() or "download.mp4"
    stem = sanitize_filename_part(Path(raw).stem, max_length=max_length) or "download"
    suffix = sanitize_filename_part(Path(raw).suffix.lstrip("."))
    return f"{stem}.{suffix}" if suffix else stem


def sanitize_filename_part(value: str, max_length: int = 160) -> str:
    """Loại ký tự không an toàn trong một phần tên file, giới hạn độ dài."""
    clean = _SAFE_NAME_PATTERN.sub("", value or "").strip()
    clean = _SPACE_PATTERN.sub("_", clean)
    clean = clean.strip("._- ")
    clean = clean[:max_length]
    return clean.rstrip("._- ")


def unique_filename(output_dir: Path, filename: str) -> str:
    """Nếu file đã tồn tại thì thêm `_02`, `_03`.

    Ngoại lệ: file còn `<tên>.aria2` bên cạnh = bản tải dở (app bị tắt giữa chừng) → giữ đúng tên để aria2c
    `--continue` tải tiếp; trước đây bản dở + `.aria2` nằm lại và tool tải bản mới `_02` (1221_pra, 1222_ing).
    """
    path = output_dir / filename
    if not path.exists() or path.with_name(path.name + ".aria2").exists():
        return filename

    stem = path.stem
    suffix = path.suffix
    for index in range(2, 1000):
        next_name = f"{stem}_{index:02d}{suffix}"
        if not (output_dir / next_name).exists():
            return next_name

    return f"{stem}_{output_dir.stat().st_mtime_ns}{suffix}"
