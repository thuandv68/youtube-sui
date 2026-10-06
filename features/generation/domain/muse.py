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


# Batch: nhiều prompt đánh số trong 1 tin, mỗi prompt có mã asset_id trong ngoặc vuông.
# Khảo sát trang thật (2026-10-06, batch 3 prompt): Muse trả cả batch trong 1 lượt sau ~85s,
# ghi "[B901]" ngay trước video của mã đó, tên file video chứa mã viết thường
# ("media-generation-b901-red-kite-meadow-0-<uuid>.mp4"), prompt bị từ chối thì ghi
# "[B902] không tạo được (vi phạm chính sách nội dung)".
MUSE_BATCH_MIN = 1
MUSE_BATCH_MAX = 10
MUSE_BATCH_DEFAULT = 3
# Muse khuyên 3–5 prompt/tin; lớn hơn thì chờ lâu hơn và một sự cố làm lỗi cả batch.
MUSE_BATCH_RECOMMENDED_MAX = 5
# Mỗi prompt thêm trong batch được chờ thêm chừng này trước khi báo quá giờ.
MUSE_TIMEOUT_EXTRA_PER_VIDEO = 3 * 60
MUSE_BATCH_RULES = (
    "Quy tắc cho cả đoạn chat này: mỗi tin tôi gửi là 1 batch prompt đánh số, mỗi prompt có mã trong ngoặc vuông. "
    "Mỗi prompt là 1 video 16:9 riêng. Gửi vào model NGUYÊN VĂN từng prompt: không gộp, không expand, "
    "không để subagent viết lại, không thêm câu im lặng. Video im lặng mặc định. "
    "Trước mỗi video ghi đúng mã của prompt đó (ví dụ [B001]), tên file video bắt đầu bằng mã đó. "
    "Prompt nào lỗi/bị từ chối thì ghi mã + lý do ngắn. Không cần giải thích gì thêm."
)
_CODE_RE = re.compile(r"\[([^\[\]\s]{1,64})\]")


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


# ---------- batch nhiều prompt / tin ----------


def build_batch_body(items: list[tuple[str, str]]) -> str:
    """Danh sách đánh số `N. [mã] Tạo video 16:9: prompt` (mỗi prompt 1 dòng) từ các cặp (asset_id, prompt)."""
    lines = []
    for number, (code, prompt) in enumerate(items, start=1):
        request = re.sub(r"\s+", " ", build_video_request(prompt))
        lines.append(f"{number}. [{code}] {request}")
    return "\n".join(lines)


def build_batch_message(items: list[tuple[str, str]], first_in_chat: bool = False) -> str:
    body = build_batch_body(items)
    return f"{MUSE_BATCH_RULES}\n\n{body}" if first_in_chat else body


def batch_match_key(items: list[tuple[str, str]]) -> str:
    """Khóa tìm lại tin batch: bắt đầu từ dòng 1 (có mã) nên không trùng batch khác."""
    return message_match_key(build_batch_body(items))


def batch_timeout_seconds(count: int) -> int:
    return MUSE_TIMEOUT_SECONDS + max(0, count - 1) * MUSE_TIMEOUT_EXTRA_PER_VIDEO


def _tokens(text: str) -> list[str]:
    return [t for t in re.split(r"[^0-9a-z]+", _fold(text)) if t]


def _contains_run(haystack: list[str], needle: list[str]) -> bool:
    n = len(needle)
    return n > 0 and any(haystack[i : i + n] == needle for i in range(len(haystack) - n + 1))


def code_in_filename(label: str, codes: list[str]) -> str:
    """Mã duy nhất có trong tên file video (so theo cụm chữ-số: "H01_A01" khớp "...-h01-a01-...")."""
    words = _tokens(label)
    found = [code for code in codes if _contains_run(words, _tokens(code))]
    # Mã này là một phần của mã kia ("B01" trong "B01-2"): giữ mã dài nhất nếu chỉ còn một.
    found = [c for c in found if not any(o != c and _contains_run(_tokens(o), _tokens(c)) for o in found)]
    return found[0] if len(found) == 1 else ""


def match_batch_reply(seq: list[dict], codes: list[str]) -> dict[str, dict]:
    """Ghép câu trả lời Muse (chữ và video theo thứ tự trên trang) với các mã của batch.

    `seq`: [{"text": ...} | {"video": index, "label": ..., "has_src": bool}].
    Video thuộc mã ghi gần nhất phía trước nó; tên file có mã thì phải khớp, lệch nhau thì
    không gán (không đoán). Kết quả theo mã: {"video": index|None, "has_src", "note": chữ Muse
    viết sau mã, "conflict": lý do nếu không chắc}.
    """
    by_fold = {_fold(code): code for code in codes}
    result: dict[str, dict] = {code: {"video": None, "has_src": False, "note": "", "conflict": ""} for code in codes}
    current = ""
    for item in seq:
        if "video" in item:
            in_name = code_in_filename(str(item.get("label") or ""), codes)
            code = in_name or current
            if in_name and current and in_name != current:
                for c in (in_name, current):
                    result[c]["conflict"] = f"Video {item.get('label')!s} ghi sau [{current}] nhưng tên file là mã {in_name}"
                continue
            if not code:
                continue
            slot = result[code]
            if slot["video"] is not None:
                slot["conflict"] = "Muse trả hơn 1 video cho mã này"
                continue
            slot["video"] = int(item["video"])
            slot["has_src"] = bool(item.get("has_src"))
            current = ""
            continue
        text = str(item.get("text") or "")
        pos = 0
        for found in _CODE_RE.finditer(text):
            if current:
                result[current]["note"] = (result[current]["note"] + " " + text[pos : found.start()]).strip()
            current = by_fold.get(_fold(found.group(1)), "")
            pos = found.end()
        if current:
            result[current]["note"] = (result[current]["note"] + " " + text[pos:]).strip()
    for slot in result.values():
        if slot["conflict"]:
            slot["video"] = None
    return result
