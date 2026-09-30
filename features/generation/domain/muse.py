"""Rule thuần cho tạo video qua Muse (muse.ai): nội dung tin gửi và khóa nhận diện tin trong chat."""

from __future__ import annotations

import re
import unicodedata

# Giá trị ghi vào cột `provider` của CSV cho video tạo bằng Muse.
MUSE_PROVIDER = "muse"
MUSE_VIDEO_PREFIX = "Tạo video 16:9"
# Muse không trả % tiến trình: dùng thời gian trung bình để ước tính, quá timeout thì báo lỗi.
MUSE_EXPECTED_SECONDS = 180
MUSE_TIMEOUT_SECONDS = 15 * 60
MUSE_JOB_LABEL = "Muse · 16:9"
MATCH_KEY_CHARS = 80
# Nhắc quy tắc ở tin đầu tiên của mỗi đoạn chat mới (đoạn chat mới không có lịch sử trao đổi trước đó).
MUSE_CHAT_RULES = (
    "Quy tắc cho cả đoạn chat này: mỗi tin tôi gửi là 1 video 16:9 riêng. Gửi vào model NGUYÊN VĂN prompt tôi đưa: "
    "không expand, không để subagent viết lại, không thêm câu im lặng. Video im lặng mặc định. "
    "Chỉ trả video, không cần giải thích."
)


def _fold(text: str) -> str:
    # lower() (không dùng casefold) để khớp toLowerCase() bên JavaScript.
    return unicodedata.normalize("NFC", text or "").lower()


def build_video_request(prompt: str) -> str:
    """Phần yêu cầu video của tin; prompt chưa yêu cầu "Tạo video 16:9" thì thêm vào đầu."""
    text = (prompt or "").strip()
    if _fold(MUSE_VIDEO_PREFIX) in re.sub(r"\s+", " ", _fold(text)):
        return text
    return f"{MUSE_VIDEO_PREFIX}: {text}"


def build_muse_message(prompt: str, first_in_chat: bool = False) -> str:
    """Tin gửi Muse cho một prompt; tin đầu tiên của đoạn chat có thêm phần nhắc quy tắc."""
    request = build_video_request(prompt)
    return f"{MUSE_CHAT_RULES}\n\n{request}" if first_in_chat else request


def prompt_match_key(prompt: str) -> str:
    """Khóa tìm lại tin của một prompt, không phụ thuộc phần nhắc quy tắc đứng trước."""
    return message_match_key(build_video_request(prompt))


def message_match_key(message: str) -> str:
    """Khóa tìm lại tin đã gửi trong chat: chỉ giữ chữ/số (bỏ khác biệt do Muse render markdown).

    Phải khớp với hàm `norm` trong providers/muse/dom_scripts.py.
    """
    folded = _fold(message)
    return "".join(ch for ch in folded if ch.isalnum())[:MATCH_KEY_CHARS]
