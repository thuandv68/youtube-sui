"""Danh mục AI engine/model mà tool hỗ trợ (dùng cho Settings UI và validate settings)."""

from __future__ import annotations


OPENAI_MODEL_OPTIONS = [
    "gpt-5-nano",
    "gpt-5.4-nano",
    "gpt-5-mini",
    "gpt-4.1-mini",
    "gpt-5.4-mini",
    "gpt-5.6-luna",
    "gpt-5.6-terra",
    "gpt-5.6-sol",
]
OPENAI_RECOMMENDED_MODELS = {
    "gpt-5-nano": "Rẻ nhất, phù hợp khi cần tiết kiệm chi phí.",
    "gpt-5.4-nano": "Phù hợp các tác vụ ranking/classification gọn.",
    "gpt-5-mini": "Mặc định khuyên dùng cho tool này.",
}
OPENAI_MODEL_BADGES = {
    "gpt-5-nano": ("★ khuyên dùng", OPENAI_RECOMMENDED_MODELS["gpt-5-nano"]),
    "gpt-5.4-nano": ("★ khuyên dùng", OPENAI_RECOMMENDED_MODELS["gpt-5.4-nano"]),
    "gpt-5-mini": ("★ khuyên dùng", OPENAI_RECOMMENDED_MODELS["gpt-5-mini"]),
    "gpt-5.6-luna": ("mới/khối lượng lớn", "Dòng mới, phù hợp workload lớn cần cân bằng tốc độ và chi phí."),
}
DEFAULT_OPENAI_MODEL = "gpt-5-mini"

AI_ENGINE_API = "api"
AI_ENGINE_CODEX_CLI = "codex_cli"
AI_ENGINE_OPTIONS = (AI_ENGINE_API, AI_ENGINE_CODEX_CLI)

DEFAULT_CODEX_MODEL = "gpt-5.5"
DEFAULT_CODEX_REASONING_EFFORT = "high"
# (label hiển thị, value lưu settings) - khớp danh sách model/reasoning Codex CLI hỗ trợ.
CODEX_MODEL_OPTIONS = [
    ("GPT-5.5 · Mặc định", "gpt-5.5"),
    ("GPT-5.6 Luna", "gpt-5.6-luna"),
    ("GPT-5.6 Terra", "gpt-5.6-terra"),
    ("GPT-5.6 Sol", "gpt-5.6-sol"),
]
CODEX_REASONING_OPTIONS = [
    ("Trung bình", "medium"),
    ("Cao", "high"),
    ("Rất cao", "xhigh"),
]
CODEX_MODEL_VALUES = {value for _, value in CODEX_MODEL_OPTIONS}
CODEX_REASONING_EFFORT_OPTIONS = [value for _, value in CODEX_REASONING_OPTIONS]


def is_recommended_openai_model(model: str) -> bool:
    """Kiểm tra model có được gắn nhãn recommend trong UI hay không."""
    return model in OPENAI_RECOMMENDED_MODELS
