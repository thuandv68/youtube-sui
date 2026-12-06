"""Ghi file an toàn khi mất điện / tắt máy đột ngột.

Ghi ra file tạm, `flush` + `fsync` cho dữ liệu xuống đĩa, RỒI mới `os.replace`.
Thiếu `fsync`, Windows có thể ghi xong việc đổi tên + kích thước file nhưng chưa ghi
nội dung → mất điện là file còn lại toàn byte 0 (đã gặp: CSV beat 1110_pri, 2026-11-10).

`keep_backup=True` giữ thêm `<file>.bak` = bản tốt ngay trước lần ghi này, để bộ đọc
khôi phục được nếu file chính vẫn hỏng.
"""

from __future__ import annotations

import os
from pathlib import Path


BACKUP_SUFFIX = ".bak"
CORRUPT_SUFFIX = ".corrupt"


def backup_path(path: str | Path) -> Path:
    path = Path(path)
    return path.with_name(path.name + BACKUP_SUFFIX)


def is_zero_filled(data: bytes) -> bool:
    """File có nội dung nhưng toàn byte 0 — dấu hiệu ghi dở khi mất điện."""
    return bool(data) and not data.strip(b"\0")


def looks_corrupt(path: str | Path) -> bool:
    """File văn bản bị hỏng kiểu mất điện: rỗng hoặc có byte 0."""
    try:
        data = Path(path).read_bytes()
    except OSError:
        return False
    return not data or b"\0" in data


def write_bytes_atomic(path: str | Path, data: bytes, *, keep_backup: bool = False) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if keep_backup:
        _refresh_backup(path)
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "wb") as handle:
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(tmp, path)
    _fsync_dir(path.parent)


def write_text_atomic(
    path: str | Path,
    text: str,
    *,
    encoding: str = "utf-8",
    keep_backup: bool = False,
) -> None:
    """Ghi text nguyên văn (không đổi `\\n`), an toàn khi mất điện."""
    write_bytes_atomic(path, text.encode(encoding), keep_backup=keep_backup)


def restore_from_backup(path: str | Path) -> bool:
    """File chính hỏng mà `.bak` còn tốt → đưa `.bak` về chỗ cũ, giữ file hỏng thành `.corrupt`.

    Trả True nếu đã khôi phục.
    """
    path = Path(path)
    bak = backup_path(path)
    if not bak.is_file() or looks_corrupt(bak):
        return False
    data = bak.read_bytes()
    if path.exists():
        os.replace(path, path.with_name(path.name + CORRUPT_SUFFIX))
    write_bytes_atomic(path, data)
    return True


def ensure_readable_text(path: str | Path) -> str:
    """Trước khi đọc CSV: file hỏng thì khôi phục từ `.bak`.

    Trả "" nếu file ổn, "restored" nếu vừa khôi phục, "corrupt" nếu hỏng mà không cứu được.
    """
    if not looks_corrupt(path):
        return ""
    return "restored" if restore_from_backup(path) else "corrupt"


CORRUPT_CSV_MESSAGE = (
    "File CSV trống hoặc bị hỏng (thường do mất điện / tắt máy khi tool đang ghi), "
    "và không có bản sao lưu .bak để khôi phục:\n{path}\n\nHãy tạo lại file CSV."
)


def _refresh_backup(path: Path) -> None:
    """Chép bản hiện tại sang `.bak` — chỉ khi bản hiện tại còn tốt (không đè `.bak` tốt bằng file hỏng)."""
    try:
        data = path.read_bytes()
    except OSError:
        return
    if not data or b"\0" in data:
        return
    bak = backup_path(path)
    try:
        if bak.is_file() and bak.read_bytes() == data:
            return
    except OSError:
        pass
    write_bytes_atomic(bak, data)


def _fsync_dir(folder: Path) -> None:
    # Windows không mở được thư mục để fsync; NTFS tự ghi nhật ký metadata.
    if os.name == "nt":
        return
    try:
        fd = os.open(folder, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)
