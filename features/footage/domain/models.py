"""Domain model dùng chung cho workflow footage."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from uuid import uuid4


ROW_PENDING = "pending"
ROW_SEARCHING = "searching"
ROW_SCORING = "scoring"
ROW_FOUND = "found"
ROW_NO_RESULT = "no_result"
ROW_ERROR = "error"
ROW_AI_ERROR = "ai_error"
ROW_SKIPPED = "skipped"
# Row đã có sẵn asset trong CSV -> bỏ qua search. Tách 2 trạng thái để phân biệt
# asset có sẵn từ trước với asset do chính tool tải về ở lần chạy trước.
ROW_ASSET_PREFILLED = "asset_prefilled"
ROW_ASSET_DOWNLOADED = "asset_downloaded"
ROW_ASSET_REUSED = "asset_reused"

CANDIDATE_NEW = "new"
CANDIDATE_DOWNLOAD_PENDING = "download_pending"
CANDIDATE_DOWNLOADING = "downloading"
CANDIDATE_DOWNLOADED = "downloaded"
CANDIDATE_DOWNLOAD_ERROR = "download_error"
CANDIDATE_DOWNLOAD_STOPPED = "download_stopped"
CANDIDATE_REUSED = "reused"


@dataclass
class SearchInputRow:
    """Một dòng CSV tương ứng với một yêu cầu chọn 1 stock tốt nhất."""

    row_id: str
    row_number: int
    beat_id: str
    main_idea: str
    visual_query: str
    avoid: str
    item_type: str = "stock-video"
    min_media_length: str = ""
    max_media_length: str = ""
    script: str = ""
    provider: str = ""
    path: str = ""
    asset_id: str = ""
    status: str = ROW_PENDING
    error: str = ""


@dataclass
class StockCandidate:
    """Một stock asset ứng viên được lấy từ trang kết quả Envato."""

    candidate_id: str
    source_row_id: str
    source_row_number: int
    beat_id: str
    main_idea: str
    visual_query: str
    avoid: str
    search_query: str
    title: str
    item_url: str
    item_type: str = "stock-video"
    thumbnail_url: str = ""
    preview_video_url: str = ""
    duration: str = ""
    file_size_mb: float = 0.0
    selected_format: str = ""
    raw_metadata: dict[str, Any] = field(default_factory=dict)
    status: str = CANDIDATE_NEW
    download_status: str = CANDIDATE_DOWNLOAD_PENDING
    download_filename: str = ""
    download_error: str = ""
    provider: str = ""
    path: str = ""
    asset_id: str = ""
    created_at: str = field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))


@dataclass
class SelectionResult:
    """Kết quả chọn 1 candidate đại diện cho row (bằng AI scoring hoặc rule-based)."""

    candidate: StockCandidate
    method: str
    message: str = ""
    usage: dict[str, Any] = field(default_factory=dict)
    debug: dict[str, Any] = field(default_factory=dict)
    # Chỉ có giá trị với Codex CLI: thread/session id để job_runner lưu lại và resume cho row sau.
    session_id: str = ""


def new_id(prefix: str) -> str:
    """Tạo id ngắn, dễ đọc trong log/debug."""
    return f"{prefix}_{uuid4().hex[:12]}"
