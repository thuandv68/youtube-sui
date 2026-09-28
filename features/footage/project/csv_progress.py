"""Ghi nhớ những row đã được CHÍNH TOOL điền `provider`/`path` vào CSV.

Cần thiết để phân biệt 2 trường hợp trông giống hệt nhau khi mở lại 1 CSV:

- Row có sẵn `path` từ trước khi chạy tool (asset tái sử dụng từ kho có sẵn).
- Row được tool điền trong lần chạy trước rồi dừng giữa chừng.

Cả hai đều bị bỏ qua khi search, nhưng trạng thái hiển thị khác nhau nên phải nhớ được.

Khác với recovery: file này khoá theo **đường dẫn CSV**, không theo nội dung. Tool ghi
`provider`/`path` vào chính CSV đó nên nội dung đổi liên tục — khoá theo nội dung sẽ mất
dấu ngay sau lần ghi đầu tiên.
"""

from __future__ import annotations

import hashlib
import json
import time
from dataclasses import dataclass, field
from pathlib import Path

from app.paths import user_data_dir
from features.footage.domain.models import (
    CANDIDATE_REUSED,
    ROW_ASSET_DOWNLOADED,
    ROW_ASSET_PREFILLED,
    ROW_ASSET_REUSED,
    SearchInputRow,
    StockCandidate,
)


PROGRESS_DIR_NAME = "csv_progress"


@dataclass
class CsvProgress:
    """Danh sách row mà tool đã điền vào 1 file CSV cụ thể."""

    csv_path: Path
    filled_rows: dict[str, dict] = field(default_factory=dict)

    @classmethod
    def load(cls, csv_path: str | Path) -> "CsvProgress":
        path = Path(csv_path)
        state_file = progress_path_for_csv(path)
        if not state_file.is_file():
            return cls(csv_path=path)
        try:
            raw = json.loads(state_file.read_text(encoding="utf-8"))
        except Exception:
            return cls(csv_path=path)
        rows = raw.get("filled_rows") if isinstance(raw, dict) else None
        return cls(csv_path=path, filled_rows=rows if isinstance(rows, dict) else {})

    def was_filled_by_tool(self, row: SearchInputRow) -> bool:
        return row_progress_key(row) in self.filled_rows

    def download_status_of(self, row: SearchInputRow) -> str:
        """Trạng thái download lúc tool điền row này (downloaded / reused)."""
        entry = self.filled_rows.get(row_progress_key(row))
        return str(entry.get("download_status") or "") if isinstance(entry, dict) else ""

    def mark_filled(self, row_key: str, provider: str, path: str, download_status: str = "") -> None:
        """Ghi nhận tool vừa điền provider/path cho 1 row."""
        if not row_key:
            return
        self.filled_rows[row_key] = {
            "provider": str(provider or ""),
            "path": str(path or ""),
            "download_status": str(download_status or ""),
            "at": time.time(),
        }
        self.save()

    def clear(self) -> None:
        """Xoá toàn bộ tiến độ đã ghi (dùng khi user chọn chạy lại từ đầu)."""
        self.filled_rows = {}
        state_file = progress_path_for_csv(self.csv_path)
        try:
            state_file.unlink(missing_ok=True)
        except Exception:
            pass

    def save(self) -> None:
        state_file = progress_path_for_csv(self.csv_path)
        payload = {
            "csv_path": str(Path(self.csv_path).resolve()),
            "filled_rows": self.filled_rows,
        }
        try:
            state_file.parent.mkdir(parents=True, exist_ok=True)
            tmp = state_file.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp.replace(state_file)
        except Exception:
            # Chỉ là dữ liệu hiển thị trạng thái; hỏng file không được làm gãy workflow.
            pass


def apply_existing_asset_status(rows: list[SearchInputRow], csv_path: Path | str) -> tuple[int, int]:
    """Đánh dấu row đã có `path` trong CSV để bỏ qua khi search.

    Phân biệt asset có sẵn từ trước với asset do chính tool điền ở lần chạy trước.
    Trả về (số row có sẵn, số row do tool điền).

    Phải gọi lại mỗi khi reset trạng thái row (ví dụ lúc bấm Start chạy lại từ đầu),
    nếu không row có asset sẽ mất dấu và bị search lại gây lãng phí.
    """
    progress = CsvProgress.load(csv_path)
    prefilled = 0
    by_tool = 0
    for row in rows:
        if not str(row.path or "").strip():
            continue
        if progress.was_filled_by_tool(row):
            row.status = (
                ROW_ASSET_REUSED
                if progress.download_status_of(row) == CANDIDATE_REUSED
                else ROW_ASSET_DOWNLOADED
            )
            by_tool += 1
        else:
            row.status = ROW_ASSET_PREFILLED
            prefilled += 1
    return prefilled, by_tool


def progress_key(row_number: int, beat_id: str, visual_query: str, asset_id: str = "") -> str:
    """Khoá ổn định cho 1 row: không đổi khi tool ghi provider/path vào CSV."""
    payload = {
        "row_number": int(row_number or 0),
        "asset_id": str(asset_id or beat_id or "").strip(),
        "visual_query": str(visual_query or "").strip(),
    }
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]


def row_progress_key(row: SearchInputRow) -> str:
    return progress_key(row.row_number, row.beat_id, row.visual_query, row.asset_id)


def candidate_progress_key(candidate: StockCandidate) -> str:
    """Candidate dùng `source_row_number` cho cùng row đó."""
    return progress_key(candidate.source_row_number, candidate.beat_id, candidate.visual_query, candidate.asset_id)


def progress_dir() -> Path:
    return user_data_dir() / PROGRESS_DIR_NAME


def progress_path_for_csv(csv_path: str | Path) -> Path:
    """Khoá theo đường dẫn tuyệt đối của CSV, KHÔNG theo nội dung file."""
    resolved = str(Path(csv_path).resolve()).lower()
    digest = hashlib.sha256(resolved.encode("utf-8")).hexdigest()[:20]
    return progress_dir() / f"{digest}.json"
