"""Builder tạo Envato search URL từ template người dùng cấu hình."""

from __future__ import annotations

from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from providers.stock.envato.constants import DEFAULT_ENVATO_SEARCH_URL_TEMPLATE


def build_stock_video_search_url(query: str, search_url_template: str = DEFAULT_ENVATO_SEARCH_URL_TEMPLATE) -> str:
    """Tạo URL search video bằng cách thay query param `term`."""
    return build_envato_search_url(query, search_url_template)


def build_envato_search_url(
    query: str,
    search_url_template: str = DEFAULT_ENVATO_SEARCH_URL_TEMPLATE,
    overrides: dict[str, str] | None = None,
) -> str:
    """Tạo URL search Envato bằng cách thay `term` và các filter override nếu có."""
    template = normalize_search_url_template(search_url_template)
    parts = urlsplit(template)
    params = parse_qsl(parts.query, keep_blank_values=True)
    clean_overrides = {
        str(key).strip(): str(value).strip()
        for key, value in (overrides or {}).items()
        if str(key).strip() and str(value).strip()
    }

    next_params: list[tuple[str, str]] = []
    term_replaced = False
    used_overrides: set[str] = set()
    for key, value in params:
        if key == "term":
            next_params.append((key, query))
            term_replaced = True
        elif key in clean_overrides:
            next_params.append((key, clean_overrides[key]))
            used_overrides.add(key)
        else:
            next_params.append((key, value))

    if not term_replaced:
        next_params.insert(0, ("term", query))
    for key, value in clean_overrides.items():
        if key not in used_overrides:
            next_params.append((key, value))

    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(next_params), parts.fragment))


def normalize_search_url_template(value: str, default_template: str = DEFAULT_ENVATO_SEARCH_URL_TEMPLATE) -> str:
    """Chuẩn hóa template URL; nếu rỗng hoặc sai domain thì dùng template mặc định."""
    template = (value or "").strip()
    if not template:
        return default_template

    parts = urlsplit(template)
    if parts.scheme not in {"http", "https"}:
        return default_template
    if parts.netloc.lower() != "app.envato.com":
        return default_template
    if parts.path.rstrip("/") != "/search":
        return default_template

    return template


def is_valid_search_url_template(value: str) -> bool:
    """Kiểm tra URL template có đúng trang search Envato hay không."""
    return normalize_search_url_template(value) == (value or "").strip()


def default_search_url_preview(query: str = "tiger") -> str:
    """Tạo URL preview từ template mặc định."""
    return build_stock_video_search_url(query, DEFAULT_ENVATO_SEARCH_URL_TEMPLATE)
