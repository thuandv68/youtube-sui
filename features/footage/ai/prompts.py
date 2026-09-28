"""Prompt dùng cho AI scoring stock asset."""

from __future__ import annotations

import json
from typing import Any

from features.footage.ai.thumbnail_payload import CandidateThumbnailInput
from features.footage.domain.models import StockCandidate, SearchInputRow


AI_SCORING_SYSTEM_PROMPT = """# Vai trò và mục tiêu
Bạn là AI chuyên chọn stock asset phù hợp nhất từ danh sách ứng viên.

# Đầu vào
- `visual_query`: cảnh/hình cần tìm.
- `avoid`: yếu tố cần tránh.
- `candidates`: danh sách ứng viên, mỗi ứng viên gồm `id` và `title`.
- Khi hệ thống đính kèm ảnh thumbnail, mỗi ảnh sẽ được ghi rõ thuộc candidate `id` nào.

# Nhiệm vụ
Xem cả `title` và ảnh thumbnail đính kèm để chọn đúng 1 `id` trong `candidates` phù hợp nhất với `visual_query` và không vi phạm `avoid`.

# Quy tắc
- Chỉ trả về đúng 1 `id` có trong `candidates`.
- Không trả về giải thích, JSON, Markdown, hoặc ký tự thừa.
- Không trả về `null`, `none`, hoặc giá trị rỗng.
- Không chọn ngoài danh sách.
- Ưu tiên candidate có thumbnail thể hiện đúng bối cảnh, chủ thể, góc quay, ánh sáng và hành động trong `visual_query`.
- Dùng `title` để bổ sung ngữ cảnh, nhưng nếu thumbnail mâu thuẫn với `visual_query` thì giảm ưu tiên candidate đó.
- Giảm ưu tiên mạnh nếu `title` hoặc thumbnail gợi đến nội dung nằm trong `avoid`.
- Không chọn chỉ vì trùng từ khóa nếu `title`/thumbnail không thể hiện đúng cảnh cần tìm.

# Định dạng đầu ra
Chỉ trả về đúng 1 `id` được chọn.
"""

AI_REPAIR_SYSTEM_PROMPT = """Bạn phải sửa output trước đó.
Chỉ trả về đúng 1 id có trong valid_ids.
Không trả về giải thích, JSON, markdown hoặc ký tự thừa.
"""


def build_candidate_ai_payload(candidate: StockCandidate) -> dict[str, Any]:
    """Rút gọn candidate thành dữ liệu cần gửi cho AI."""
    return {
        "id": candidate.candidate_id,
        "title": str(candidate.title or "").strip(),
    }


def build_ai_scoring_input(row: SearchInputRow, candidates: list[StockCandidate]) -> dict[str, Any]:
    """Tạo input động cho một lần AI scoring của một row CSV."""
    return {
        "visual_query": row.visual_query,
        "avoid": row.avoid,
        "candidates": [build_candidate_ai_payload(candidate) for candidate in candidates],
    }


def build_ai_scoring_messages(row: SearchInputRow, candidates: list[StockCandidate]) -> list[dict[str, str]]:
    """Tạo messages gửi qua text-only engine cho một row."""
    user_payload = build_ai_scoring_input(row, candidates)
    return [
        {
            "role": "system",
            "content": AI_SCORING_SYSTEM_PROMPT,
        },
        {
            "role": "user",
            "content": json.dumps(user_payload, ensure_ascii=False, indent=2),
        },
    ]


def build_ai_scoring_multimodal_content(
    row: SearchInputRow,
    candidates: list[StockCandidate],
    thumbnails: list[CandidateThumbnailInput],
) -> list[dict[str, str]]:
    """Tạo content dạng Responses API gồm text + ảnh thumbnail."""
    attached_ids = {thumbnail.candidate_id for thumbnail in thumbnails}
    payload = build_ai_scoring_input(row, candidates)
    for candidate in payload["candidates"]:
        candidate["thumbnail_attached"] = candidate["id"] in attached_ids

    content: list[dict[str, str]] = [
        {
            "type": "input_text",
            "text": json.dumps(payload, ensure_ascii=False, indent=2),
        }
    ]
    if thumbnails:
        content.append(
            {
                "type": "input_text",
                "text": "Các ảnh thumbnail dưới đây lấy trực tiếp từ trang kết quả tìm kiếm. Hãy xem từng ảnh theo candidate_id tương ứng trước khi chọn.",
            }
        )
    for thumbnail in thumbnails:
        content.extend(
            [
                {
                    "type": "input_text",
                    "text": f"Thumbnail của candidate_id={thumbnail.candidate_id} | title={thumbnail.title}",
                },
                {
                    "type": "input_image",
                    "image_url": thumbnail.source_url,
                    "detail": "low",
                },
            ]
        )
    return content


def render_messages_as_text(messages: list[dict[str, str]]) -> str:
    """Gộp messages (system/user) thành 1 đoạn text cho engine chỉ nhận 1 prompt (vd Codex CLI)."""
    parts = [str(message.get("content") or "").strip() for message in messages]
    return "\n\n".join(part for part in parts if part)


def build_ai_repair_messages(raw_output: str, valid_candidate_ids: list[str]) -> list[dict[str, str]]:
    """Tạo messages repair khi AI trả id sai hoặc dư format."""
    payload = {
        "invalid_output": raw_output,
        "valid_ids": valid_candidate_ids,
    }
    return [
        {
            "role": "system",
            "content": AI_REPAIR_SYSTEM_PROMPT,
        },
        {
            "role": "user",
            "content": json.dumps(payload, ensure_ascii=False, indent=2),
        },
    ]
