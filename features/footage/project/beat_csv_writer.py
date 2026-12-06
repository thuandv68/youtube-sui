"""Cập nhật các cột sử dụng asset trong CSV nguồn."""

from __future__ import annotations

import csv
import io
from pathlib import Path

from app.atomic_io import looks_corrupt, restore_from_backup, write_text_atomic


ASSET_USAGE_COLUMNS = ("provider", "path")


def update_beat_asset_usage(
    csv_path: str | Path,
    *,
    row_number: int,
    beat_id: str = "",
    asset_id: str = "",
    provider: str,
    path: str,
) -> None:
    """Write `provider` và `path` vào đúng row asset trong CSV nguồn."""
    source_path = Path(csv_path)
    if looks_corrupt(source_path):
        # Không ghi đè gì lên file hỏng; lấy lại bản `.bak` rồi mới cập nhật.
        if not restore_from_backup(source_path):
            raise ValueError(f"CSV bị hỏng (có thể do mất điện) và không có bản .bak: {source_path}")
    rows, fieldnames = _read_csv(source_path)
    if not rows:
        return

    target = _find_target_row(rows, row_number=row_number, asset_id=asset_id, beat_id=beat_id)
    clean_id = str(asset_id or beat_id or "").strip()
    if target is None:
        raise ValueError(f"Không tìm thấy row CSV cho asset {clean_id}")

    target["provider"] = str(provider or "").strip()
    target["path"] = str(path or "").strip()
    for column in ASSET_USAGE_COLUMNS:
        if column not in fieldnames:
            fieldnames.append(column)

    _write_csv_atomic(source_path, fieldnames, rows)


def _read_csv(path: Path) -> tuple[list[dict[str, str]], list[str]]:
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        fieldnames = list(reader.fieldnames or [])
        rows = [dict(row) for row in reader]
    return rows, fieldnames


def _find_target_row(
    rows: list[dict[str, str]],
    *,
    row_number: int,
    asset_id: str = "",
    beat_id: str = "",
) -> dict[str, str] | None:
    clean_asset = str(asset_id or "").strip()
    clean_beat = str(beat_id or "").strip()
    index = row_number - 2

    if clean_asset:
        if 0 <= index < len(rows) and str(rows[index].get("asset_id") or "").strip() == clean_asset:
            return rows[index]
        for row in rows:
            if str(row.get("asset_id") or "").strip() == clean_asset:
                return row
        return None

    if 0 <= index < len(rows):
        row = rows[index]
        if not clean_beat or str(row.get("beat_id") or "").strip() == clean_beat:
            return row

    for row in rows:
        if str(row.get("beat_id") or "").strip() == clean_beat:
            return row
    return None


def _write_csv_atomic(path: Path, fieldnames: list[str], rows: list[dict[str, str]]) -> None:
    """Ghi lại CSV an toàn khi mất điện; giữ `<csv>.bak` là bản tốt trước đó."""
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=fieldnames, extrasaction="ignore")
    writer.writeheader()
    for row in rows:
        writer.writerow({name: row.get(name, "") for name in fieldnames})
    write_text_atomic(path, buffer.getvalue(), encoding="utf-8-sig", keep_backup=True)
