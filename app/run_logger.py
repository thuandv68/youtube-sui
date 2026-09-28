"""Ghi log runtime ra file theo từng lần chạy."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from app.paths import run_log_dir


MAX_RUN_LOG_FILES = 20


class RunLogger:
    """Logger file nhỏ cho workflow run hiện tại."""

    def __init__(self, max_files: int = MAX_RUN_LOG_FILES) -> None:
        self.max_files = max_files
        self.log_path: Path | None = None

    def start_new_run(self) -> Path:
        """Tạo file log mới và dọn log run cũ."""
        log_dir = run_log_dir()
        self._cleanup_old_logs(log_dir)
        self.log_path = log_dir / f"run_{datetime.now():%Y%m%d_%H%M%S}.log"
        self.log_path.write_text("", encoding="utf-8")
        return self.log_path

    def write(self, level: str, message: str) -> None:
        """Append một dòng log nếu run logger đã được mở."""
        if not self.log_path:
            return
        line = f"{datetime.now():%Y-%m-%d %H:%M:%S} {level} {message}\n"
        try:
            with self.log_path.open("a", encoding="utf-8") as handle:
                handle.write(line)
        except OSError:
            return

    def _cleanup_old_logs(self, log_dir: Path) -> None:
        logs = sorted(log_dir.glob("run_*.log"), key=lambda path: path.stat().st_mtime, reverse=True)
        for path in logs[max(0, self.max_files - 1) :]:
            try:
                path.unlink()
            except OSError:
                continue
