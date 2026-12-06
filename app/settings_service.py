"""Settings service cho cấu hình tool."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, fields
from pathlib import Path
from typing import Any

from features.footage.ai.model_catalog import (
    AI_ENGINE_API,
    AI_ENGINE_OPTIONS,
    CODEX_MODEL_VALUES,
    CODEX_REASONING_EFFORT_OPTIONS,
    DEFAULT_CODEX_MODEL,
    DEFAULT_CODEX_REASONING_EFFORT,
    DEFAULT_OPENAI_MODEL,
    OPENAI_MODEL_OPTIONS,
)
from app.atomic_io import write_text_atomic
from app.paths import user_data_dir
from providers.stock.envato.constants import (
    DEFAULT_ENVATO_PHOTO_SEARCH_URL_TEMPLATE,
    DEFAULT_ENVATO_SEARCH_URL_TEMPLATE,
)
from providers.stock.envato.search_url_builder import normalize_search_url_template
from providers.stock.shared.api_keys import parse_api_keys


DEFAULT_MAX_SCROLL_ATTEMPTS_PER_QUERY = 8
DEFAULT_PAGE_LOAD_WAIT_SECONDS = 3.5
DEFAULT_SCROLL_WAIT_SECONDS = 1.7
DEFAULT_AI_RETRY_ENABLED = False
DEFAULT_AI_RETRY_ATTEMPTS = 1
DEFAULT_VIDEO_SIZE_LIMIT_ENABLED = True
DEFAULT_VIDEO_MAX_SIZE_MB = 100
@dataclass
class AppSettings:
    """Các thông số người dùng có thể chỉnh trong Settings."""

    top_results_per_query: int = 10
    browser_zoom: float = 0.4
    search_url_template: str = DEFAULT_ENVATO_SEARCH_URL_TEMPLATE
    photo_search_url_template: str = DEFAULT_ENVATO_PHOTO_SEARCH_URL_TEMPLATE
    pexels_api_key: str = ""
    pixabay_api_key: str = ""
    dvids_api_key: str = ""
    auto_download_results: bool = False
    save_downloads_to_database: bool = True
    video_size_limit_enabled: bool = DEFAULT_VIDEO_SIZE_LIMIT_ENABLED
    video_max_size_mb: int = DEFAULT_VIDEO_MAX_SIZE_MB
    proxy_socks5_enabled: bool = False
    proxy_host: str = ""
    proxy_port: int = 0
    proxy_username: str = ""
    proxy_password: str = ""
    ai_scoring_enabled: bool = False
    ai_thumbnail_scoring_enabled: bool = False
    ai_engine: str = AI_ENGINE_API
    openai_api_key: str = ""
    openai_model: str = DEFAULT_OPENAI_MODEL
    codex_model: str = DEFAULT_CODEX_MODEL
    codex_reasoning_effort: str = DEFAULT_CODEX_REASONING_EFFORT
    ai_retry_enabled: bool = DEFAULT_AI_RETRY_ENABLED
    ai_retry_attempts: int = DEFAULT_AI_RETRY_ATTEMPTS
    max_scroll_attempts_per_query: int = DEFAULT_MAX_SCROLL_ATTEMPTS_PER_QUERY
    page_load_wait_seconds: float = DEFAULT_PAGE_LOAD_WAIT_SECONDS
    scroll_wait_seconds: float = DEFAULT_SCROLL_WAIT_SECONDS


def settings_path() -> Path:
    """Đường dẫn file settings local."""
    return user_data_dir() / "settings.json"


def load_settings() -> AppSettings:
    """Load settings, tự bỏ qua key không thuộc cấu hình hiện tại."""
    path = settings_path()
    if not path.is_file():
        return AppSettings()

    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return AppSettings()

    if not isinstance(raw, dict):
        return AppSettings()

    valid_names = {field.name for field in fields(AppSettings)}
    clean: dict[str, Any] = {key: value for key, value in raw.items() if key in valid_names}
    settings = AppSettings(**clean)
    return normalize_settings(settings)


def save_settings(settings: AppSettings) -> None:
    """Lưu settings ra JSON."""
    normalized = normalize_settings(settings)
    path = settings_path()
    write_text_atomic(path, json.dumps(asdict(normalized), ensure_ascii=False, indent=2), keep_backup=True)


def normalize_settings(settings: AppSettings) -> AppSettings:
    """Chuẩn hóa range để tránh giá trị lỗi từ UI hoặc file JSON."""
    settings.top_results_per_query = clamp_int(settings.top_results_per_query, 1, 50)
    settings.browser_zoom = clamp_float(settings.browser_zoom, 0.25, 1.0)
    settings.search_url_template = normalize_search_url_template(settings.search_url_template)
    settings.photo_search_url_template = normalize_search_url_template(
        settings.photo_search_url_template,
        DEFAULT_ENVATO_PHOTO_SEARCH_URL_TEMPLATE,
    )
    # Pexels cho phép nhiều key (mỗi dòng 1 key) để tự xoay vòng khi hết hạn mức.
    settings.pexels_api_key = "\n".join(parse_api_keys(settings.pexels_api_key))
    settings.pixabay_api_key = str(settings.pixabay_api_key or "").strip()
    settings.dvids_api_key = str(settings.dvids_api_key or "").strip()
    settings.auto_download_results = bool(settings.auto_download_results)
    settings.save_downloads_to_database = bool(settings.save_downloads_to_database)
    settings.video_size_limit_enabled = bool(settings.video_size_limit_enabled)
    settings.video_max_size_mb = clamp_int(settings.video_max_size_mb, 1, 2048)
    settings.proxy_socks5_enabled = bool(settings.proxy_socks5_enabled)
    settings.proxy_host = str(settings.proxy_host or "").strip()
    settings.proxy_port = clamp_int(settings.proxy_port, 0, 65535)
    settings.proxy_username = str(settings.proxy_username or "").strip()
    settings.proxy_password = str(settings.proxy_password or "").strip()
    if settings.proxy_socks5_enabled and (not settings.proxy_host or not settings.proxy_port):
        settings.proxy_socks5_enabled = False
    settings.ai_scoring_enabled = bool(settings.ai_scoring_enabled)
    settings.ai_thumbnail_scoring_enabled = bool(settings.ai_thumbnail_scoring_enabled)
    if settings.ai_engine not in AI_ENGINE_OPTIONS:
        settings.ai_engine = AI_ENGINE_API
    settings.openai_api_key = str(settings.openai_api_key or "").strip()
    if settings.openai_model not in OPENAI_MODEL_OPTIONS:
        settings.openai_model = DEFAULT_OPENAI_MODEL
    if settings.codex_model not in CODEX_MODEL_VALUES:
        settings.codex_model = DEFAULT_CODEX_MODEL
    if settings.codex_reasoning_effort not in CODEX_REASONING_EFFORT_OPTIONS:
        settings.codex_reasoning_effort = DEFAULT_CODEX_REASONING_EFFORT
    settings.ai_retry_enabled = bool(settings.ai_retry_enabled)
    settings.ai_retry_attempts = clamp_int(settings.ai_retry_attempts, 1, 3)
    settings.max_scroll_attempts_per_query = DEFAULT_MAX_SCROLL_ATTEMPTS_PER_QUERY
    settings.page_load_wait_seconds = DEFAULT_PAGE_LOAD_WAIT_SECONDS
    settings.scroll_wait_seconds = DEFAULT_SCROLL_WAIT_SECONDS
    return settings


def clamp_int(value: Any, minimum: int, maximum: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        number = minimum
    return max(minimum, min(maximum, number))


def clamp_float(value: Any, minimum: float, maximum: float) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        number = minimum
    return max(minimum, min(maximum, number))
