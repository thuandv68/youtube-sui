"""Đọc các dòng item_type=veo3 từ CSV project."""

from __future__ import annotations

import csv
import re
from pathlib import Path

from app.atomic_io import CORRUPT_CSV_MESSAGE, ensure_readable_text
from features.generation.domain.models import JOB_DONE, VideoJob
from infrastructure.downloads.renamer import sanitize_filename_part


class VideoCsvError(ValueError):
    """CSV không dùng được cho tạo video."""


ITEM_TYPE_COLUMNS = ("item_type", "itemType", "itemtype")
VEO3_ITEM_TYPE = "veo3"
# Video VEO3 nằm chung thư mục footage cạnh CSV, giống module Tìm footage.
OUTPUT_DIR_NAME = "footage"
REFERENCE_COLUMNS = ("ref", "reference", "reference_image", "reference_images")
IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"}
VIDEO_SUFFIXES = {".mp4", ".webm", ".mov", ".m4v"}


def output_dir_for_csv(csv_path: str | Path) -> Path:
    return Path(csv_path).resolve().parent / OUTPUT_DIR_NAME


def video_path_for(csv_path: str | Path, asset_id: str, ext: str = "mp4") -> Path:
    """File video của một asset: `<thư mục CSV>/footage/<asset_id>.mp4`."""
    name = sanitize_filename_part(asset_id) or "asset"
    return output_dir_for_csv(csv_path) / f"{name}.{ext}"


def load_veo3_jobs(path: str | Path) -> list[VideoJob]:
    """Trả danh sách job theo thứ tự CSV.

    Dòng được coi là xong khi cột `path` trỏ tới file có thật, hoặc đã có
    `footage/<asset_id>.mp4` (phòng khi lần trước tải xong nhưng không ghi được CSV).
    """
    csv_path = Path(path)
    if not csv_path.is_file():
        raise VideoCsvError(f"Không tìm thấy file CSV: {csv_path}")

    if ensure_readable_text(csv_path) == "corrupt":
        raise VideoCsvError(CORRUPT_CSV_MESSAGE.format(path=csv_path))

    jobs: list[VideoJob] = []
    try:
        with csv_path.open("r", encoding="utf-8-sig", newline="") as handle:
            reader = csv.DictReader(handle)
            fieldnames = set(reader.fieldnames or [])
            if not fieldnames:
                raise VideoCsvError("File CSV không có header.")
            missing = [name for name in ("asset_id", "visual_query") if name not in fieldnames]
            if not any(name in fieldnames for name in ITEM_TYPE_COLUMNS):
                missing.append("item_type")
            if missing:
                raise VideoCsvError("CSV thiếu cột bắt buộc: " + ", ".join(missing))

            for row_number, raw in enumerate(reader, start=2):
                if _item_type(raw) != VEO3_ITEM_TYPE:
                    continue
                asset_id = (raw.get("asset_id") or "").strip()
                prompt = (raw.get("visual_query") or "").strip()
                if not asset_id or not prompt:
                    continue
                recorded = (raw.get("path") or "").strip()
                job = VideoJob(
                    index=len(jobs) + 1,
                    row_number=row_number,
                    asset_id=asset_id,
                    prompt=prompt,
                    reference_paths=_reference_paths(csv_path, raw, recorded),
                )
                existing = _existing_video(csv_path, asset_id, recorded)
                if existing:
                    job.status = JOB_DONE
                    job.path = existing
                jobs.append(job)
    except (csv.Error, UnicodeDecodeError) as exc:
        # UI chỉ bắt VideoCsvError; lỗi parse lọt ra là app im lặng không báo gì.
        raise VideoCsvError(f"Không đọc được file CSV ({exc}):\n{csv_path}") from exc

    if not jobs:
        raise VideoCsvError("CSV không có dòng item_type=veo3 nào có asset_id và visual_query.")
    return jobs


def _existing_video(csv_path: Path, asset_id: str, recorded: str) -> str:
    # `path=ref/foo.png` là ảnh đầu vào cho Muse, không phải asset video đã hoàn tất.
    if recorded and Path(recorded).suffix.lower() in VIDEO_SUFFIXES:
        path = Path(recorded).expanduser()
        candidates = [path] if path.is_absolute() else [csv_path.parent / path, path]
        for candidate in candidates:
            if candidate.is_file():
                return str(candidate.resolve())
    default = video_path_for(csv_path, asset_id)
    return str(default) if default.is_file() else ""


def _reference_paths(csv_path: Path, raw: dict[str, str], recorded: str) -> list[str]:
    """Đọc ảnh ref từ cột `ref`/`reference`; tương thích CSV hiện tại dùng `path=ref/...`.

    Đường dẫn `ref/foo.png` trong CSV nằm ở thư mục project (cạnh `beats/`), nên thử cả
    thư mục chứa CSV và thư mục cha của nó. Giữ cả đường dẫn chưa tồn tại để runner báo lỗi rõ ràng.
    """
    values = [raw.get(name) or "" for name in REFERENCE_COLUMNS]
    if Path(recorded).suffix.lower() in IMAGE_SUFFIXES:
        values.append(recorded)
    result: list[str] = []
    for value in values:
        for item in re.split(r"[;|\n]+", value):
            item = item.strip()
            if not item or Path(item).suffix.lower() not in IMAGE_SUFFIXES:
                continue
            path = Path(item).expanduser()
            if path.is_absolute():
                resolved = path.resolve()
            else:
                candidates = [csv_path.parent / path, csv_path.parent.parent / path]
                resolved = next((p.resolve() for p in candidates if p.is_file()), candidates[0].resolve())
            text = str(resolved)
            if text not in result:
                result.append(text)
    return result


def _item_type(raw: dict[str, str]) -> str:
    for name in ITEM_TYPE_COLUMNS:
        value = (raw.get(name) or "").strip().lower()
        if value:
            return value
    return ""
