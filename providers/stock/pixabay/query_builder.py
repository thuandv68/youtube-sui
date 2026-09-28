"""Rút gọn `visual_query` trong CSV thành query hợp lệ cho Pixabay.

Pixabay giới hạn param `q` tối đa 100 ký tự (vượt là HTTP 400) và match theo tag,
nên câu mô tả cảnh quay dài kiểu "Shot 1: ... Shot 2: ..." vừa vượt giới hạn vừa
cho ra rất ít kết quả. Module này chuyển câu mô tả đó thành vài keyword chính.

Envato và Pexels không có giới hạn này nên vẫn dùng nguyên `visual_query`.
"""

from __future__ import annotations

import re

from features.footage.domain.rule_scorer import STOP_WORDS


PIXABAY_MAX_QUERY_LENGTH = 100
# Đo thực tế: query 9 keyword vẫn trả totalHits=500 (mức trần Pixabay), nên giữ
# nhiều keyword để sát ý query gốc; ràng buộc thật là giới hạn 100 ký tự bên dưới.
DEFAULT_MAX_KEYWORDS = 12

# "Shot 1:", "shot 2 -", "Cảnh 3:" ... là chỉ dẫn dựng phim, không phải nội dung cần tìm.
SHOT_MARKER_PATTERN = re.compile(r"\b(?:shot|scene|c[aả]nh)\s*\d+\s*[:.\-]?", re.IGNORECASE)

# Từ chỉ kỹ thuật quay/phong cách/không khí - Pixabay không gắn tag theo mấy từ này,
# để lại chỉ làm loãng query vì Pixabay match AND giữa các từ.
CAMERA_WORDS = {
    "angle",
    "background",
    "camera",
    "cinematic",
    "clip",
    "closeup",
    "dolly",
    "documentary",
    "fast",
    "footage",
    "grounded",
    "handheld",
    "historical",
    "image",
    "mood",
    "moody",
    "motion",
    "pan",
    "panning",
    "photo",
    "reflective",
    "scene",
    "shot",
    "shots",
    "slow",
    "steady",
    "steadycam",
    "still",
    "tracking",
    "video",
    "wide",
    "zoom",
}

# Giới từ/động từ/trạng từ phổ biến: không phải tag ảnh, nhưng lại hay đứng đầu câu
# mô tả nên dễ lọt vào top keyword nếu không lọc.
FILLER_WORDS = {
    "about",
    "above",
    "across",
    "after",
    "against",
    "along",
    "among",
    "around",
    "before",
    "behind",
    "below",
    "beneath",
    "beside",
    "between",
    "beyond",
    "carry",
    "carries",
    "collect",
    "collects",
    "come",
    "comes",
    "down",
    "during",
    "give",
    "gives",
    "goes",
    "hold",
    "holds",
    "inside",
    "into",
    "leak",
    "leaks",
    "look",
    "looks",
    "made",
    "make",
    "makes",
    "move",
    "moves",
    "near",
    "off",
    "onto",
    "out",
    "outside",
    "over",
    "pass",
    "past",
    "put",
    "reveal",
    "reveals",
    "show",
    "shows",
    "slows",
    "take",
    "takes",
    "through",
    "toward",
    "towards",
    "under",
    "until",
    "upon",
    "walk",
    "walks",
    "watch",
    "watches",
    "while",
    "within",
    "without",
}

IGNORED_WORDS = STOP_WORDS | CAMERA_WORDS | FILLER_WORDS


def build_pixabay_query(visual_query: str, max_keywords: int = DEFAULT_MAX_KEYWORDS) -> str:
    """Trả về query keyword ngắn cho Pixabay, luôn <= 100 ký tự.

    Query ngắn sẵn (<= 100 ký tự, ít từ) được giữ gần như nguyên vẹn để không làm
    hỏng các query vốn đã là keyword tốt.
    """
    keywords = extract_keywords(visual_query, max_keywords)
    if keywords:
        return clamp_query_length(" ".join(keywords))
    # Không rút được keyword nào (query toàn stopword/ký tự lạ) thì cắt thô theo độ dài.
    return clamp_query_length(str(visual_query or "").strip())


def extract_keywords(visual_query: str, max_keywords: int = DEFAULT_MAX_KEYWORDS) -> list[str]:
    """Lấy tối đa `max_keywords` từ khoá có nghĩa, giữ nguyên thứ tự xuất hiện."""
    text = SHOT_MARKER_PATTERN.sub(" ", str(visual_query or "").lower())
    words = re.findall(r"[a-z0-9]+", text)

    keywords: list[str] = []
    seen: set[str] = set()
    for word in words:
        if len(word) < 3 or word in seen or word in IGNORED_WORDS:
            continue
        seen.add(word)
        keywords.append(word)
        if len(keywords) >= max_keywords:
            break
    return keywords


def clamp_query_length(query: str, max_length: int = PIXABAY_MAX_QUERY_LENGTH) -> str:
    """Cắt query theo ranh giới từ để không vượt giới hạn ký tự của Pixabay."""
    clean = " ".join(str(query or "").split())
    if len(clean) <= max_length:
        return clean
    cut = clean[:max_length]
    if " " in cut:
        cut = cut.rsplit(" ", 1)[0]
    return cut.strip()
