"""Đọc các dòng item_type=veo3 từ CSV project."""

from __future__ import annotations

import csv
from pathlib import Path

from features.generation.domain.models import JOB_DONE, VideoJob


class VideoCsvError(ValueError):
    """CSV không dùng được cho tạo video."""


ITEM_TYPE_COLUMNS = ("item_type", "itemType", "itemtype")
VEO3_ITEM_TYPE = "veo3"


def load_veo3_jobs(path: str | Path) -> list[VideoJob]:
    """Trả danh sách job theo thứ tự CSV; dòng đã có `path` tồn tại trên đĩa được coi là xong."""
    csv_path = Path(path)
    if not csv_path.is_file():
        raise VideoCsvError(f"Không tìm thấy file CSV: {csv_path}")

    jobs: list[VideoJob] = []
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
            existing = (raw.get("path") or "").strip()
            if existing and Path(existing).is_file():
                job.status = JOB_DONE
                job.path = existing
            jobs.append(job)

    if not jobs:
        raise VideoCsvError("CSV không có dòng item_type=veo3 nào có asset_id và visual_query.")
    return jobs


def _item_type(raw: dict[str, str]) -> str:
    for name in ITEM_TYPE_COLUMNS:
        value = (raw.get(name) or "").strip().lower()
        if value:
            return value
    return ""
