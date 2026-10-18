"""Rule thuần cho tạo video qua Meta AI (meta.ai): nội dung tin batch, ghép video với mã, nhận biết hết quota.

Khảo sát trang thật (2026-10-15, chế độ "Suy nghĩ"):
- 1 tin nhiều prompt đánh số có mã: Meta tạo song song, batch 5 prompt xong ~95s, mỗi video 1280×720, 10s, có tiếng.
- Video đứng TRƯỚC, mã "[B001]" là dòng chữ ngay DƯỚI video (ngược với Muse); file video trên fbcdn
  không chứa mã.
- Hết quota: không có video, chữ "[B104_A176] lỗi - quota video tạm hết" (tool trả
  "Media generation quota exhausted for this request."). Meta không cho biết hạn mức/giờ mở lại;
  thực tế một tài khoản free hết quota sau ~10 video.
"""

from __future__ import annotations

import re

from features.generation.domain.muse import batch_match_key, build_batch_body, match_batch_reply

# Giá trị ghi vào cột `provider` của CSV cho video tạo bằng Meta AI.
META_PROVIDER = "meta"
META_EXPECTED_SECONDS = 120
META_TIMEOUT_SECONDS = 10 * 60
META_TIMEOUT_EXTRA_PER_VIDEO = 60
META_JOB_LABEL = "Meta AI · 16:9"
# Meta khuyên mỗi lượt vài prompt rồi nghỉ, tránh bị đưa vào hàng đợi chậm.
META_REST_BETWEEN_BATCHES_MS = 45_000
# Đoạn chat dài thì chậm và dễ quên quy tắc: gửi đủ chừng này video thì mở đoạn chat mới.
META_VIDEOS_PER_CHAT = 15
# Không biết Meta mở lại quota lúc nào: tài khoản hết quota nghỉ chừng này giờ rồi mới thử lại.
META_QUOTA_COOLDOWN_HOURS = 6
# Trần an toàn mỗi tài khoản mỗi ngày (Meta: dùng đều 30–50 video/ngày vẫn ổn).
META_DAILY_CAP = 50

META_BATCH_RULES = (
    "Quy tắc cho cả đoạn chat này: mỗi tin tôi gửi là 1 batch prompt đánh số, mỗi prompt có mã trong ngoặc vuông. "
    "Mỗi prompt là 1 video 16:9 riêng. Gửi vào model NGUYÊN VĂN từng prompt: không gộp, không expand, "
    "không tự thêm yêu cầu nào, kể cả về âm thanh. "
    "Ngay dưới mỗi video ghi đúng mã của prompt đó (ví dụ [B001]). "
    "Prompt nào lỗi/bị từ chối thì ghi mã + lý do ngắn. Không cần giải thích gì thêm."
)

# Chữ Meta viết khi hết quota tạo video (tiếng Việt hoặc tiếng Anh, khớp rộng).
QUOTA_RE = re.compile(
    r"quota|hết lượt|hạn mức|rate.?limit|usage limit|too many requests|giới hạn (tạo|sử dụng|dùng)",
    re.IGNORECASE,
)


def build_meta_message(items: list[tuple[str, str]], first_in_chat: bool = False) -> str:
    """Tin batch gửi Meta (cả khi chỉ 1 prompt: luôn có mã để ghép video)."""
    body = build_batch_body(items)
    return f"{META_BATCH_RULES}\n\n{body}" if first_in_chat else body


def meta_match_key(items: list[tuple[str, str]]) -> str:
    return batch_match_key(items)


def meta_timeout_seconds(count: int) -> int:
    return META_TIMEOUT_SECONDS + max(0, count - 1) * META_TIMEOUT_EXTRA_PER_VIDEO


def _codes_before_videos(seq: list[dict], codes: list[str]) -> bool:
    """Mã đứng trước video (kiểu Muse) hay sau video (kiểu Meta): xem thứ đầu tiên xuất hiện."""
    folded = [code.lower() for code in codes]
    for item in seq:
        if "video" in item:
            return False
        text = str(item.get("text") or "").lower()
        if any(f"[{code}]" in text for code in folded):
            return True
    return True


def match_meta_reply(seq: list[dict], codes: list[str]) -> dict[str, dict]:
    """Ghép video với mã. Meta ghi mã ngay dưới video: đảo thứ tự rồi dùng luật "mã đứng trước video".

    Model đôi khi ghi mã trước video: nhận ra theo thứ xuất hiện đầu tiên và dùng thẳng luật của Muse.
    """
    if _codes_before_videos(seq, codes):
        return match_batch_reply(seq, codes)
    return match_batch_reply(list(reversed(seq)), codes)


def is_quota_note(text: str) -> bool:
    return bool(QUOTA_RE.search(text or ""))
