"""Kiểu dữ liệu và lỗi dùng chung cho mọi AI engine (OpenAI API, Codex CLI, ...)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


class AIEngineError(RuntimeError):
    """Lỗi khi gọi một AI engine bất kỳ để chọn candidate."""


@dataclass
class AIEngineResult:
    """Kết quả rút gọn từ một lần gọi AI engine."""

    text: str
    usage: dict[str, Any] = field(default_factory=dict)
    raw: dict[str, Any] = field(default_factory=dict)
    # Chỉ có giá trị với Codex CLI (thread/session id để resume); OpenAI API không có khái niệm này.
    session_id: str = ""
