"""Log chi tiết cho module VEO3: mỗi lần chọn CSV một file trong data/logs/veo3/."""

from __future__ import annotations

import json
import platform
from datetime import datetime
from pathlib import Path
from typing import Any

from app.constants import APP_VERSION
from app.paths import user_data_dir

MAX_LOG_FILES = 30
MAX_FIELD_CHARS = 2000


def veo3_log_dir() -> Path:
    path = user_data_dir() / "logs" / "veo3"
    path.mkdir(parents=True, exist_ok=True)
    return path


class VideoLogger:
    """Ghi cả dòng hiển thị cho người dùng (INFO/WARN/ERROR…) lẫn dòng DIAG kỹ thuật."""

    def __init__(self, max_files: int = MAX_LOG_FILES) -> None:
        self.max_files = max_files
        self.log_path: Path | None = None

    def start(self, csv_path: Path) -> Path:
        log_dir = veo3_log_dir()
        self._cleanup(log_dir)
        stem = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in csv_path.stem)[:60] or "veo3"
        self.log_path = log_dir / f"veo3_{stem}_{datetime.now():%Y%m%d_%H%M%S}.log"
        try:
            import PySide6

            qt = PySide6.__version__
        except Exception:  # noqa: BLE001 - chỉ để ghi thông tin môi trường
            qt = "?"
        self.log_path.write_text("", encoding="utf-8")
        self.write("DIAG", f"app={APP_VERSION} python={platform.python_version()} pyside6={qt} os={platform.platform()}")
        self.write("DIAG", f"csv={csv_path}")
        return self.log_path

    def write(self, level: str, message: str) -> None:
        if not self.log_path:
            return
        line = f"{datetime.now():%Y-%m-%d %H:%M:%S.%f}"[:-3] + f" {level:<7} {message}\n"
        try:
            with self.log_path.open("a", encoding="utf-8") as handle:
                handle.write(line)
        except OSError:
            return

    def _cleanup(self, log_dir: Path) -> None:
        logs = sorted(log_dir.glob("veo3_*.log"), key=lambda path: path.stat().st_mtime, reverse=True)
        for path in logs[max(0, self.max_files - 1):]:
            try:
                path.unlink()
            except OSError:
                continue


def compact(value: Any) -> str:
    """JSON một dòng, cắt bớt chuỗi dài (base64) để log không phình to."""

    def trim(item: Any) -> Any:
        if isinstance(item, str) and len(item) > MAX_FIELD_CHARS:
            return f"{item[:80]}…<{len(item)} ký tự>"
        if isinstance(item, dict):
            return {key: trim(val) for key, val in item.items()}
        if isinstance(item, list):
            return [trim(val) for val in item]
        return item

    try:
        return json.dumps(trim(value), ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        return repr(value)[:MAX_FIELD_CHARS]
