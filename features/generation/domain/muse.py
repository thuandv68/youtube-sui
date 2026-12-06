"""Rule thuần cho tạo video qua Muse (muse.ai): nội dung tin gửi và khóa nhận diện tin trong chat."""

from __future__ import annotations

import re
import unicodedata
from pathlib import Path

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
    "không expand, không để subagent viết lại, không tự thêm yêu cầu nào, kể cả về âm thanh. "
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
    "không để subagent viết lại, không tự thêm yêu cầu nào, kể cả về âm thanh. "
    "Trước mỗi video ghi đúng mã của prompt đó (ví dụ [B001]), tên file video bắt đầu bằng mã đó. "
    "Prompt nào lỗi/bị từ chối thì ghi mã + lý do ngắn. Không cần giải thích gì thêm."
)
_CODE_RE = re.compile(r"\[([^\[\]\s]{1,64})\]")

# ---------- chủ thể có thật: ảnh khung đầu sửa từ ảnh thật ----------
# Test 2026-11-20 (wiki viet-prompt-video-muse, T01–T14): chủ thể ít người biết / mới ra thì chỉ chữ hoặc gắn ảnh
# tham chiếu đều vẽ sai; cách đạt nhất là Muse Image SỬA ảnh thật (giữ máy, xoá chữ, đổi nền) làm ảnh đầu cho video.
# Skill chia-beat đặt ảnh thật + chu_the.txt ở <thư mục CSV>/footage/anh_tham_chieu/; không có thư mục = chạy như cũ.
SUBJECT_DIR_PARTS = ("footage", "anh_tham_chieu")
SUBJECT_NAMES_FILE = "chu_the.txt"
SUBJECT_IMAGE_EXTS = (".jpg", ".jpeg", ".png", ".webp")
# Muse Image tối đa 4 ảnh / lượt trả lời → 3 clip có chủ thể / tin (còn 1 suất sửa lại ảnh).
SUBJECT_BATCH_MAX = 3
SUBJECT_IMAGES_MAX = 6
# Có ảnh đầu vào thì Muse Video ra 1248×704 (ảnh dọc lẫn vào: 1152×752); Muse chuẩn hoá bằng lệnh này trước khi giao.
MUSE_NORMALIZE_CMD = (
    'ffmpeg -i in.mp4 -vf "scale=1280:720:force_original_aspect_ratio=increase,crop=1280:720" '
    "-c:v libx264 -pix_fmt yuv420p -r 24 -c:a copy out.mp4"
)


def load_subject(folder: Path) -> dict | None:
    """Đọc `chu_the.txt` (dòng 1 = tên chủ thể đúng như trong prompt, các dòng sau = tên phụ) + ảnh thật trong thư mục.

    Thiếu tên hoặc thiếu ảnh → None (tool chạy như cũ).
    """
    names_file = folder / SUBJECT_NAMES_FILE
    if not folder.is_dir() or not names_file.is_file():
        return None
    names = [line.strip() for line in names_file.read_text(encoding="utf-8-sig").splitlines() if line.strip()]
    images = sorted(p for p in folder.iterdir() if p.is_file() and p.suffix.lower() in SUBJECT_IMAGE_EXTS)
    if not names or not images:
        return None
    return {"name": names[0], "names": names, "images": [str(p) for p in images[:SUBJECT_IMAGES_MAX]]}


def is_subject_prompt(prompt: str, names: list[str]) -> bool:
    text = re.sub(r"\s+", " ", _fold(prompt))
    return any(_fold(name) in text for name in names if name)


def build_subject_note(name: str, image_names: list[str]) -> str:
    """Lệnh đặt trước batch có chủ thể: mỗi mã = sửa ảnh thật thành khung đầu → video từ ảnh đó → chuẩn hoá 1280×720."""
    files = ", ".join(image_names)
    return (
        f"CHỦ THỂ CÓ THẬT — áp cho MỌI mã trong tin này: các clip dưới đây có {name}. Ảnh đính kèm là ảnh THẬT của "
        f"{name}, tên file ghi góc chụp: {files}. Với TỪNG mã làm đúng 4 bước, không hỏi:\n"
        f"1. Chọn 1 ảnh thật có góc gần nhất với cảnh ĐẦU TIÊN của prompt. Không ảnh nào gần góc thì ở bước 2 tạo ảnh "
        f"mới, lấy 1–2 ảnh thật làm tham chiếu.\n"
        f"2. Dùng Muse Image SỬA ảnh đó thành ảnh khung đầu: giữ nguyên chiếc {name} đúng từng chi tiết hình học (số "
        f"lượng và vị trí TRÊN/DƯỚI của động cơ, quạt, cánh, bánh, gầu, ống khói…); xoá mọi chữ, số, logo, số đăng ký; "
        f"đổi nền, ánh sáng, bối cảnh theo cảnh đầu của prompt (bỏ từ chuyển động máy quay); không chữ, không logo, "
        f"không số. Tự xem ảnh: sai dáng, sai số lượng/vị trí hoặc còn chữ thì sửa lại 1 lần.\n"
        f"3. Tạo video bằng Muse Video với ảnh khung đầu đó là ảnh ĐẦU TIÊN VÀ DUY NHẤT + snapshot_id của ảnh + prompt "
        f"NGUYÊN VĂN. Đây là ngoại lệ duy nhất của quy tắc nguyên văn: chỉ thêm ảnh, không sửa chữ prompt.\n"
        f"4. Chuẩn hoá video về đúng 1280x720, 24fps trước khi giao: {MUSE_NORMALIZE_CMD}. Mỗi mã chỉ hiện ĐÚNG 1 "
        f"video là bản đã chuẩn hoá, ghi [mã] ngay trước video, tên file bắt đầu bằng mã.\n\n"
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
