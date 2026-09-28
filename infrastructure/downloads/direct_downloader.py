"""Direct URL downloader for API-backed providers such as Pexels."""

from __future__ import annotations

import time
from urllib.request import ProxyHandler, Request, build_opener, urlopen

from PySide6.QtCore import QThread, Signal

from infrastructure.downloads.accelerated_downloader import (
    AcceleratedDownloadProgress,
    AcceleratedDownloadRequest,
    AcceleratedDownloadResult,
    format_bytes,
    format_speed,
)
from infrastructure.downloads.download_logger import DownloadLogger


class DirectDownloader(QThread):
    """Stream a direct asset URL to disk without using the embedded browser."""

    progress = Signal(str)
    progress_detail = Signal(object)
    download_finished = Signal(object)

    def __init__(
        self,
        request: AcceleratedDownloadRequest,
        logger: DownloadLogger | None = None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.request = request
        self.logger = logger
        self._cancelled = False
        self._last_logged_percent = -1

    def cancel(self) -> None:
        self._cancelled = True

    def run(self) -> None:
        started_at = time.monotonic()
        output_path = self.request.output_dir / self.request.filename
        self.request.output_dir.mkdir(parents=True, exist_ok=True)

        try:
            request = Request(
                self.request.url,
                headers=self._headers(),
            )
            opener = (
                build_opener(ProxyHandler({"http": self.request.proxy_url, "https": self.request.proxy_url}))
                if self.request.proxy_url
                else None
            )
            with (opener.open(request, timeout=60) if opener else urlopen(request, timeout=60)) as response:
                total = _safe_int(response.headers.get("Content-Length"))
                downloaded = 0
                with output_path.open("wb") as handle:
                    while True:
                        if self._cancelled:
                            raise RuntimeError("download_cancelled")
                        chunk = response.read(1024 * 1024)
                        if not chunk:
                            break
                        handle.write(chunk)
                        downloaded += len(chunk)
                        self._emit_progress(downloaded, total, started_at)
        except Exception as exc:
            message = f"{self.request.beat}: direct download error: {exc}"
            self._write_log("ERROR", message)
            self.download_finished.emit(AcceleratedDownloadResult(False, message))
            return

        elapsed = max(0.001, time.monotonic() - started_at)
        size = output_path.stat().st_size if output_path.is_file() else 0
        if size <= 0:
            message = f"{self.request.beat}: direct download error: empty file"
            self._write_log("ERROR", message)
            self.download_finished.emit(AcceleratedDownloadResult(False, message, elapsed_seconds=elapsed))
            return

        average_speed = size / elapsed
        message = (
            f"{self.request.beat}: download completed | engine=direct | "
            f"avg={format_speed(average_speed)} | size={format_bytes(size)} | time={elapsed:.1f}s"
        )
        self._write_log("SUCCESS", message)
        self.download_finished.emit(
            AcceleratedDownloadResult(
                success=True,
                message=message,
                elapsed_seconds=elapsed,
                size_bytes=size,
                average_speed_bytes=average_speed,
                exit_code=0,
            )
        )

    def _headers(self) -> dict[str, str]:
        headers = {"User-Agent": self.request.user_agent or "FootageFinderAI/0.1"}
        if self.request.detail_url:
            headers["Referer"] = self.request.detail_url
        return headers

    def _emit_progress(self, downloaded: int, total: int, started_at: float) -> None:
        elapsed = max(0.001, time.monotonic() - started_at)
        percent = int(downloaded * 100 / total) if total > 0 else 0
        speed = downloaded / elapsed
        detail = AcceleratedDownloadProgress(
            beat=self.request.beat,
            percent=max(0, min(100, percent)),
            speed_bytes_per_second=speed,
            downloaded_bytes=downloaded,
            total_bytes=total,
        )
        self.progress_detail.emit(detail)
        if percent and percent >= self._last_logged_percent + 10:
            self._last_logged_percent = percent
            self.progress.emit(f"{self.request.beat}: downloading | engine=direct | {percent}%")

    def _write_log(self, level: str, message: str) -> None:
        if self.logger:
            self.logger.write(level, message)


def _safe_int(value: object) -> int:
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError):
        return 0
