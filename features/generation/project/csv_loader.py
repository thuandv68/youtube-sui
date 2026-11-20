"""Đọc các dòng item_type=veo3 từ CSV project."""

from __future__ import annotations

import csv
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
                job = VideoJob(index=len(jobs) + 1, row_number=row_number, asset_id=asset_id, prompt=prompt)
                existing = _existing_video(csv_path, asset_id, (raw.get("path") or "").strip())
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
    if recorded and Path(recorded).is_file():
        return recorded
    default = video_path_for(csv_path, asset_id)
    return str(default) if default.is_file() else ""


def _item_type(raw: dict[str, str]) -> str:
    for name in ITEM_TYPE_COLUMNS:
        value = (raw.get(name) or "").strip().lower()
        if value:
            return value
    return ""
