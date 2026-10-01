"""Parse response chấm điểm AI."""

from __future__ import annotations

import json
import re


class AIResponseParseError(ValueError):
    """AI trả về id không hợp lệ."""


def parse_selected_candidate_id(raw_text: str, valid_candidate_ids: set[str]) -> str:
    """Parse output AI và validate id nằm trong danh sách candidate hiện tại."""
    text = (raw_text or "").strip()
    if not text:
        raise AIResponseParseError("AI trả về nội dung rỗng.")

    candidates = _candidate_id_variants(text)
    for candidate_id in candidates:
        if candidate_id in valid_candidate_ids:
            return candidate_id

    raise AIResponseParseError(f"AI trả về id không hợp lệ: {text[:180]}")


def _candidate_id_variants(text: str) -> list[str]:
    values: list[str] = []
    stripped = text.strip().strip("`").strip().strip('"').strip("'").strip()
    if stripped:
        values.append(stripped)

    try:
        raw = json.loads(text)
    except json.JSONDecodeError:
        raw = None
    if isinstance(raw, str):
        values.append(raw.strip())
    elif isinstance(raw, dict):
        for key in ("id", "candidate_id", "selected_candidate_id"):
            value = raw.get(key)
            if isinstance(value, str):
                values.append(value.strip())

    for match in re.findall(r"\b(?:cand|candidate)_[a-zA-Z0-9_:-]+\b", text):
        values.append(match.strip())

    seen: set[str] = set()
    unique: list[str] = []
    for value in values:
        if value and value not in seen:
            seen.add(value)
            unique.append(value)
    return unique
