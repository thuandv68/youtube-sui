"""Logic đọc CSV request footage."""

from __future__ import annotations

import csv
from pathlib import Path

from app.atomic_io import CORRUPT_CSV_MESSAGE, ensure_readable_text
from features.footage.domain.models import SearchInputRow, new_id
from features.footage.domain.source_provider import infer_search_provider


class CsvLoadError(ValueError):
    """Lỗi dữ liệu CSV không đúng format tool."""


REQUIRED_SEARCH_COLUMNS = ("asset_id", "visual_query", "avoid")
ITEM_TYPE_COLUMNS = ("item_type", "itemType", "itemtype")
# veo3: Muse/Veo3 tạo; 3d: skill mo-hinh-3d dựng — trang tìm footage bỏ qua cả hai.
SKIPPED_ITEM_TYPES = {"veo3", "3d"}


def load_search_input_csv(path: str | Path) -> list[SearchInputRow]:
    """Đọc file CSV đầu vào và trả về queue request."""
    csv_path = Path(path)
    if not csv_path.is_file():
        raise CsvLoadError(f"Không tìm thấy file CSV: {csv_path}")

    if ensure_readable_text(csv_path) == "corrupt":
        raise CsvLoadError(CORRUPT_CSV_MESSAGE.format(path=csv_path))

    rows: list[SearchInputRow] = []
    try:
        with csv_path.open("r", encoding="utf-8-sig", newline="") as handle:
            reader = csv.DictReader(handle)
            if not reader.fieldnames:
                raise CsvLoadError("File CSV không có header.")

            fieldnames = set(reader.fieldnames)
            missing = [name for name in REQUIRED_SEARCH_COLUMNS if name not in fieldnames]
            if not any(name in fieldnames for name in ITEM_TYPE_COLUMNS):
                missing.append("item_type")
            if missing:
                raise CsvLoadError("CSV thiếu cột bắt buộc: " + ", ".join(missing))

            for row_number, raw in enumerate(reader, start=2):
                row = _build_new_format_row(row_number, raw)
                if row:
                    rows.append(row)
    except (csv.Error, UnicodeDecodeError) as exc:
        # Không để lỗi parse lọt ra ngoài: UI chỉ bắt CsvLoadError, lọt là app im lặng.
        raise CsvLoadError(f"Không đọc được file CSV ({exc}):\n{csv_path}") from exc

    if not rows:
        raise CsvLoadError("CSV không có dòng search hợp lệ.")
    return rows


def _build_new_format_row(row_number: int, raw: dict[str, str]) -> SearchInputRow | None:
    asset_id = (raw.get("asset_id") or "").strip()
    if not asset_id:
        return None

    item_type = _normalize_item_type(_raw_item_type(raw))
    if item_type in SKIPPED_ITEM_TYPES:
        return None

    visual_query = (raw.get("visual_query") or "").strip()
    if not visual_query:
        return None

    return SearchInputRow(
        row_id=new_id("row"),
        row_number=row_number,
        # Runtime dùng field beat_id ở nhiều nơi để log/filename; với CSV mới, giá trị này chính là asset_id.
        beat_id=asset_id,
        main_idea=(raw.get("main_idea") or "").strip(),
        visual_query=visual_query,
        avoid=(raw.get("avoid") or "").strip(),
        item_type=item_type,
        min_media_length=(raw.get("min_media_length") or "").strip(),
        max_media_length=(raw.get("max_media_length") or "").strip(),
        script="",
        provider=infer_search_provider(raw.get("provider"), visual_query),
        path=(raw.get("path") or "").strip(),
        asset_id=asset_id,
    )


def _raw_item_type(raw: dict[str, str]) -> str:
    for name in ITEM_TYPE_COLUMNS:
        value = (raw.get(name) or "").strip()
        if value:
            return value
    return ""


def _normalize_item_type(value: str) -> str:
    item_type = str(value or "").strip().lower()
    aliases = {
        "footage": "stock-video",
        "video": "stock-video",
        "stock_video": "stock-video",
        "stock video": "stock-video",
        "stock-video": "stock-video",
        "image": "photos",
        "photo": "photos",
        "photos": "photos",
        "veo3": "veo3",
    }
    return aliases.get(item_type, item_type or "stock-video")


