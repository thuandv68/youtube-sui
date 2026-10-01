"""Cấu hình link API video của người dùng, đọc từ `data/google_flow_api.json`.

File được tự tạo với giá trị mặc định ở lần chạy đầu. Khi deploy API lên máy chủ chỉ cần sửa
file này rồi mở lại app. Biến môi trường `FLOW_API_BASE_URL`, `FLOW_BATCHEXECUTE_PATH`,
`FLOW_ASSET_ALLOWED_HOSTS` (nếu đặt) ghi đè giá trị trong file.
"""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass
from pathlib import Path

from app.paths import user_data_dir

DEFAULT_API_BASE_URL = "http://localhost:8080/"
DEFAULT_BATCHEXECUTE_PATH = "/_/AiSandboxAngularFrontend/data/batchexecute"
DEFAULT_ASSET_ALLOWED_HOSTS = ("flow-content.google",)


@dataclass(frozen=True)
class GoogleFlowApiConfig:
    # Gốc API của người dùng, ví dụ "https://api.example.com/".
    base_url: str = DEFAULT_API_BASE_URL
    # Path endpoint RPC, nối sau base_url.
    batchexecute_path: str = DEFAULT_BATCHEXECUTE_PATH
    # Các host HTTPS được phép cho URL preview/download video do API trả về.
    asset_allowed_hosts: tuple[str, ...] = DEFAULT_ASSET_ALLOWED_HOSTS


def api_config_path() -> Path:
    return user_data_dir() / "google_flow_api.json"


def load_api_config() -> GoogleFlowApiConfig:
    path = api_config_path()
    data: dict[str, object] = {}
    if path.is_file():
        try:
            loaded = json.loads(path.read_text(encoding="utf-8"))
            data = loaded if isinstance(loaded, dict) else {}
        except (OSError, ValueError):
            data = {}
    else:
        _write_default(path)

    base_url = os.environ.get("FLOW_API_BASE_URL") or _text(data.get("base_url")) or DEFAULT_API_BASE_URL
    batchexecute_path = (
        os.environ.get("FLOW_BATCHEXECUTE_PATH") or _text(data.get("batchexecute_path")) or DEFAULT_BATCHEXECUTE_PATH
    )
    env_hosts = os.environ.get("FLOW_ASSET_ALLOWED_HOSTS")
    hosts = _hosts(env_hosts.split(",") if env_hosts else data.get("asset_allowed_hosts"))
    return GoogleFlowApiConfig(
        base_url=base_url,
        batchexecute_path=batchexecute_path,
        asset_allowed_hosts=hosts or DEFAULT_ASSET_ALLOWED_HOSTS,
    )


def _write_default(path: Path) -> None:
    payload = asdict(GoogleFlowApiConfig())
    payload["asset_allowed_hosts"] = list(DEFAULT_ASSET_ALLOWED_HOSTS)
    try:
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    except OSError:
        pass


def _text(value: object) -> str:
    return value.strip() if isinstance(value, str) else ""


def _hosts(value: object) -> tuple[str, ...]:
    if isinstance(value, str):
        value = value.split(",")
    if not isinstance(value, list):
        return ()
    return tuple(host.strip().lower() for host in value if isinstance(host, str) and host.strip())
