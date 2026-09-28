"""Lưu cấu hình trang VEO3 và các job đang tạo dở của từng CSV."""

from __future__ import annotations

import hashlib
import json
import os
from dataclasses import asdict
from pathlib import Path

from app.paths import recovery_dir, user_data_dir
from features.generation.domain.models import VideoSettings

DEFAULT_TOOL_URL = (
    "https://flow.google.com/project/1b70a44b-663c-4907-b39e-041384f247b0"
    "/tool/4792e94d-7973-4550-a9ef-e70b2166f054?mode=VIEW"
)


def settings_path() -> Path:
    return user_data_dir() / "generation_settings.json"


def load_generation_settings() -> tuple[VideoSettings, str]:
    """Trả (cấu hình video, URL tool YTS Bridge)."""
    try:
        data = json.loads(settings_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    video = data.get("video") if isinstance(data.get("video"), dict) else {}
    settings = VideoSettings(
        **{key: video[key] for key in VideoSettings.__dataclass_fields__ if key in video}
    ).normalized()
    tool_url = str(data.get("tool_url") or "").strip() or DEFAULT_TOOL_URL
    return settings, tool_url


def save_generation_settings(settings: VideoSettings, tool_url: str) -> None:
    payload = {"video": asdict(settings.normalized()), "tool_url": tool_url.strip() or DEFAULT_TOOL_URL}
    _write_json_atomic(settings_path(), payload)


def inflight_path(csv_path: str | Path) -> Path:
    key = hashlib.sha1(str(Path(csv_path).resolve()).lower().encode("utf-8")).hexdigest()[:16]
    return recovery_dir() / f"veo3_inflight_{key}.json"


def load_inflight(csv_path: str | Path) -> dict[str, dict]:
    """asset_id -> thông tin job đã gửi lên Flow nhưng app chưa nhận được video."""
    try:
        data = json.loads(inflight_path(csv_path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    jobs = data.get("jobs") if isinstance(data, dict) else None
    return jobs if isinstance(jobs, dict) else {}


def save_inflight(csv_path: str | Path, jobs: dict[str, dict]) -> None:
    path = inflight_path(csv_path)
    if not jobs:
        try:
            path.unlink()
        except FileNotFoundError:
            pass
        return
    _write_json_atomic(path, {"csv_path": str(Path(csv_path).resolve()), "jobs": jobs})


def _write_json_atomic(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)
