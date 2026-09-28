"""Xử lý file nén sau khi Envato download xong."""

from __future__ import annotations

import shutil
import uuid
import zipfile
from dataclasses import dataclass
from pathlib import Path

from infrastructure.downloads.renamer import build_download_filename, sanitize_filename_part


MEDIA_EXTENSIONS = {
    ".mp4",
    ".mov",
    ".m4v",
    ".avi",
    ".mkv",
    ".webm",
    ".jpg",
    ".jpeg",
    ".png",
    ".webp",
    ".tif",
    ".tiff",
}

SUPPORTED_ARCHIVE_EXTENSIONS = {".zip"}


@dataclass
class ArchiveProcessResult:
    """Kết quả xử lý file nén đã download."""

    processed: bool
    media_count: int = 0
    output_files: list[Path] | None = None
    message: str = ""

    @property
    def video_count(self) -> int:
        """Giữ tên field để DownloadRunner không cần biết loại media bên trong archive."""
        return self.media_count


def is_supported_archive(path: Path) -> bool:
    """Kiểm tra file có phải archive đang hỗ trợ không."""
    return path.suffix.lower() in SUPPORTED_ARCHIVE_EXTENSIONS


def process_downloaded_archive(archive_path: Path, beat_id: str, output_dir: Path) -> ArchiveProcessResult:
    """Giải nén archive, đổi tên file media bên trong, rồi xóa archive và thư mục tạm."""
    if not is_supported_archive(archive_path):
        return ArchiveProcessResult(processed=False, message="Không phải file nén đang hỗ trợ.")

    output_dir = output_dir.resolve()
    archive_path = archive_path.resolve()
    if archive_path.parent != output_dir:
        raise ValueError("Archive không nằm trong output folder của workflow download.")

    extract_dir = output_dir / f".extract_{archive_path.stem}_{uuid.uuid4().hex[:8]}"
    moved_files: list[Path] = []

    try:
        extract_dir.mkdir(parents=True, exist_ok=False)
        with zipfile.ZipFile(archive_path) as archive:
            _safe_extract_zip(archive, extract_dir)

        media_files = sorted(_iter_media_files(extract_dir), key=lambda path: str(path.relative_to(extract_dir)).lower())
        archive_stem = _archive_original_stem(archive_path, beat_id)
        for index, media_file in enumerate(media_files, start=1):
            original_name = _build_extracted_media_original_name(
                archive_stem=archive_stem,
                media_file=media_file,
                total=len(media_files),
                index=index,
            )
            final_name = build_download_filename(beat_id, original_name, output_dir)
            final_path = output_dir / final_name
            shutil.move(str(media_file), str(final_path))
            moved_files.append(final_path)

        shutil.rmtree(extract_dir, ignore_errors=True)

        if moved_files:
            archive_path.unlink(missing_ok=True)
            return ArchiveProcessResult(
                processed=True,
                media_count=len(moved_files),
                output_files=moved_files,
                message=f"Đã giải nén và lấy {len(moved_files)} file media.",
            )

        return ArchiveProcessResult(
            processed=True,
            media_count=0,
            output_files=[],
            message="File nén không có file media hỗ trợ, giữ lại archive để kiểm tra.",
        )
    except Exception:
        shutil.rmtree(extract_dir, ignore_errors=True)
        raise


def _safe_extract_zip(archive: zipfile.ZipFile, extract_dir: Path) -> None:
    """Giải nén zip sau khi kiểm tra path để tránh ghi ra ngoài thư mục tạm."""
    extract_root = extract_dir.resolve()
    for member in archive.infolist():
        target_path = (extract_root / member.filename).resolve()
        if not _is_relative_to(target_path, extract_root):
            raise ValueError(f"Archive chứa path không an toàn: {member.filename}")
        archive.extract(member, extract_root)


def _iter_media_files(root: Path):
    for path in root.rglob("*"):
        if path.is_file() and path.suffix.lower() in MEDIA_EXTENSIONS:
            yield path


def _archive_original_stem(archive_path: Path, beat_id: str) -> str:
    """Lấy lại stem gốc của archive sau khi bỏ prefix beat đã thêm lúc download."""
    stem = sanitize_filename_part(archive_path.stem)
    beat = sanitize_filename_part(beat_id or "")
    prefix = f"{beat}_"
    if beat and stem.startswith(prefix):
        stem = stem[len(prefix) :]
    return stem or "download"


def _build_extracted_media_original_name(archive_stem: str, media_file: Path, total: int, index: int) -> str:
    """Đặt tên media giải nén theo tên archive, tránh tên nội bộ generic như M7.mov."""
    suffix = media_file.suffix or ".mp4"
    if total <= 1:
        return f"{archive_stem}{suffix}"
    return f"{archive_stem}_{index:02d}{suffix}"


def _is_relative_to(path: Path, parent: Path) -> bool:
    try:
        path.relative_to(parent)
        return True
    except ValueError:
        return False
