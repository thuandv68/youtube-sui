"""Chuẩn bị URL thumbnail của kết quả tìm kiếm cho chấm điểm AI đa phương thức."""

from __future__ import annotations

import html
from dataclasses import dataclass
from urllib.parse import urlsplit

from features.footage.domain.models import StockCandidate


@dataclass(frozen=True)
class CandidateThumbnailInput:
    """Một tham chiếu thumbnail từ kết quả tìm kiếm của provider."""

    candidate_id: str
    title: str
    source_url: str


def prepare_candidate_thumbnail_inputs(
    candidates: list[StockCandidate],
    max_images: int | None = None,
) -> list[CandidateThumbnailInput]:
    """Chỉ đính kèm URL thumbnail đã có sẵn trong kết quả tìm kiếm.

    Hàm này cố ý không tải, biến đổi, kiểm tra hay sinh URL thumbnail thay thế.
    App không nên tốn thời gian tải thumbnail khi chấm điểm AI; nó truyền nguyên
    URL thumbnail gốc của provider vào request AI.
    """
    limit = len(candidates) if max_images is None else max(0, min(int(max_images), len(candidates)))
    results: list[CandidateThumbnailInput] = []
    for candidate in candidates:
        if len(results) >= limit:
            break
        url = _clean_thumbnail_url(candidate.thumbnail_url)
        if not url:
            continue
        results.append(
            CandidateThumbnailInput(
                candidate_id=candidate.candidate_id,
                title=str(candidate.title or "").strip(),
                source_url=url,
            )
        )
    return results


def _clean_thumbnail_url(raw_url: str) -> str:
    url = html.unescape(str(raw_url or "").strip())
    if not url:
        return ""
    try:
        parts = urlsplit(url)
    except ValueError:
        return ""
    if parts.scheme not in {"http", "https"} or not parts.netloc:
        return ""
    return url

