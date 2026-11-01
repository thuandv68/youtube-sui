"""Chuẩn hoá provider nguồn và source URL dùng chung cho CSV, DB và UI badge."""

from __future__ import annotations

from urllib.parse import urlsplit, urlunsplit

from features.footage.domain.models import StockCandidate


DEFAULT_SOURCE_PROVIDER = "envato"

SOURCE_PROVIDER_ALIASES = {
    "envato": "envato",
    "envato elements": "envato",
    "envato.com": "envato",
    "pexel": "pexels",
    "pexels": "pexels",
    "pexels.com": "pexels",
    "pixapay": "pixabay",
    "pixabay": "pixabay",
    "pixabay.com": "pixabay",
    "wiki": "wikimedia",
    "wikimedia": "wikimedia",
    "wikimedia commons": "wikimedia",
    "commons": "wikimedia",
    "commons.wikimedia.org": "wikimedia",
    "dvids": "dvids",
    "dvids hub": "dvids",
    "dvidshub": "dvids",
    "dvidshub.net": "dvids",
}

PROVIDER_DOMAIN_SUFFIXES = (
    ("envato.com", "envato"),
    ("pexels.com", "pexels"),
    ("pixabay.com", "pixabay"),
    ("commons.wikimedia.org", "wikimedia"),
    ("upload.wikimedia.org", "wikimedia"),
    ("dvidshub.net", "dvids"),
)


def normalize_source_provider(value: object) -> str:
    """Map giá trị provider tự do về đúng 1 trong các provider app hỗ trợ, rỗng nếu không nhận diện được."""
    provider = str(value or "").strip().lower()
    return SOURCE_PROVIDER_ALIASES.get(provider, "")


def normalize_provider(value: object) -> str:
    """Như `normalize_source_provider` nhưng giữ nguyên giá trị gốc nếu không có alias."""
    provider = str(value or "").strip().lower()
    return normalize_source_provider(provider) or provider


def infer_search_provider(value: object, visual_query: object = "") -> str:
    """Chuẩn hoá provider CSV; tự nhận query beatmap khóa đúng file Wikimedia khi cột nguồn trống."""
    provider = normalize_source_provider(value)
    if provider:
        return provider
    query = str(visual_query or "").strip().lower()
    if query.startswith("wikimedia commons file:") or query.startswith("commons file:"):
        return "wikimedia"
    return ""


def detect_source_provider(source_url: str) -> str:
    """Đoán provider theo domain của source URL."""
    host = urlsplit(source_url).netloc.lower()
    for suffix, provider in PROVIDER_DOMAIN_SUFFIXES:
        if host.endswith(suffix):
            return provider
    return ""


def resolve_source_provider(candidate: StockCandidate, source_url: str = "") -> str:
    """Ưu tiên provider trên candidate, rồi tới raw_metadata, cuối cùng mới đoán theo domain."""
    provider = normalize_provider(candidate.provider)
    if provider:
        return provider
    raw = candidate.raw_metadata if isinstance(candidate.raw_metadata, dict) else {}
    provider = normalize_provider(raw.get("provider"))
    if provider:
        return provider
    return detect_source_provider(source_url or candidate.item_url)


def normalize_source_url(url: str) -> str:
    """Chuẩn hoá source URL để làm khoá tra cứu asset trong DB (bỏ query/fragment, bỏ "/" cuối)."""
    clean_url = str(url or "").strip()
    if not clean_url:
        return ""
    parts = urlsplit(clean_url)
    if parts.scheme in {"http", "https"} and parts.netloc:
        return urlunsplit((parts.scheme, parts.netloc, parts.path.rstrip("/"), "", ""))
    if clean_url.startswith("/"):
        relative_parts = urlsplit(clean_url)
        return f"https://app.envato.com{relative_parts.path.rstrip('/')}"
    relative_parts = urlsplit(clean_url)
    return f"https://app.envato.com/{relative_parts.path.rstrip('/')}"
