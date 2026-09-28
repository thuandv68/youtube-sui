"""Logger chi tiết cho workflow download."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from app.paths import download_log_dir


MAX_DOWNLOAD_LOG_FILES = 20


class DownloadLogger:
    """Ghi log download chi tiết ra file để debug khi cần."""

    def __init__(self, max_files: int = MAX_DOWNLOAD_LOG_FILES) -> None:
        self.max_files = max_files
        self.log_path: Path | None = None

    def start_new_run(self, csv_path: Path | None = None) -> Path:
        """Tạo file log mới cho một phiên download."""
        log_dir = download_log_dir()
        self._cleanup_old_logs(log_dir)

        prefix = self._safe_stem(csv_path.stem) if csv_path else "download"
        self.log_path = log_dir / f"{prefix}_{datetime.now():%Y%m%d_%H%M%S}.log"
        self.log_path.write_text("", encoding="utf-8")
        return self.log_path

    def write(self, level: str, message: str) -> None:
        """Append một dòng log nếu logger đã được mở."""
        if not self.log_path:
            return
        line = f"{datetime.now():%Y-%m-%d %H:%M:%S} {level} {message}\n"
        try:
            with self.log_path.open("a", encoding="utf-8") as handle:
                handle.write(line)
        except OSError:
            return

    def _cleanup_old_logs(self, log_dir: Path) -> None:
        logs = sorted(log_dir.glob("*.log"), key=lambda path: path.stat().st_mtime, reverse=True)
        for path in logs[max(0, self.max_files - 1) :]:
            try:
                path.unlink()
            except OSError:
                continue

    @staticmethod
    def _safe_stem(value: str) -> str:
        safe = "".join(char if char.isalnum() or char in {"-", "_"} else "_" for char in value.strip())
        return safe[:80] or "download"
