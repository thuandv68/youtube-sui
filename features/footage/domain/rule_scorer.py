"""Chọn candidate bằng rule local (dùng khi tắt AI scoring, không gọi engine nào)."""

from __future__ import annotations

import re
import unicodedata

from features.footage.domain.models import SelectionResult, StockCandidate, SearchInputRow


STOP_WORDS = {
    "a",
    "an",
    "and",
    "are",
    "as",
    "at",
    "by",
    "for",
    "from",
    "in",
    "into",
    "is",
    "of",
    "on",
    "or",
    "the",
    "to",
    "with",
    "va",
    "voi",
    "trong",
    "tren",
    "duoi",
    "can",
    "tim",
    "hinh",
    "canh",
    "mot",
    "nhung",
    "cac",
}


def select_candidate_with_rules(row: SearchInputRow, candidates: list[StockCandidate]) -> SelectionResult:
    """Chọn candidate bằng rule local khi AI scoring tắt."""
    if not candidates:
        raise ValueError("Không có candidate để rule-based scoring.")

    want_tokens = _important_tokens(row.visual_query)
    avoid_tokens = _important_tokens(row.avoid)

    scored: list[tuple[float, int, StockCandidate]] = []
    for index, candidate in enumerate(candidates):
        title = _normalize(candidate.title)
        score = 0.0
        for token in want_tokens:
            if token in title:
                score += 2.0
        for token in avoid_tokens:
            if token in title:
                score -= 6.0

        search_query = candidate.search_query.strip()
        if search_query:
            query_norm = _normalize(search_query)
            if query_norm and query_norm in title:
                score += 3.0
            if search_query == row.visual_query.strip():
                score += 1.0

        title_len = len(title.split())
        if 4 <= title_len <= 16:
            score += 0.5
        scored.append((score, index, candidate))

    scored.sort(key=lambda item: (-item[0], item[1]))
    best_score, _, best_candidate = scored[0]
    if best_score <= 0:
        return SelectionResult(
            candidate=candidates[0],
            method="Rule fallback",
            message="Rule-based scoring không có tín hiệu rõ, fallback theo thứ tự kết quả search.",
        )
    return SelectionResult(
        candidate=best_candidate,
        method="Rule",
        message=f"Rule-based scoring chọn candidate với score={best_score:.1f}.",
    )


def _important_tokens(text: str) -> list[str]:
    tokens = re.findall(r"[a-z0-9]+", _normalize(text))
    result: list[str] = []
    seen: set[str] = set()
    for token in tokens:
        if len(token) < 3 or token in STOP_WORDS or token in seen:
            continue
        seen.add(token)
        result.append(token)
    return result


def _normalize(text: str) -> str:
    ascii_text = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode("ascii")
    return re.sub(r"\s+", " ", ascii_text.lower()).strip()
