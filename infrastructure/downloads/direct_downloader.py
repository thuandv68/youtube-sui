"""Bộ tải URL trực tiếp cho các provider dùng API như Pexels."""

from __future__ import annotations

import random
import time
from urllib.error import HTTPError
from urllib.parse import urlsplit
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
from providers.stock.wikimedia.throttle import WIKIMEDIA_REQUEST_LOCK


WIKIMEDIA_POST_DOWNLOAD_DELAY_MIN_SECONDS = 1.0
WIKIMEDIA_POST_DOWNLOAD_DELAY_MAX_SECONDS = 3.0
HTTP_429_MAX_ATTEMPTS = 3


class DirectDownloader(QThread):
    """Stream URL asset trực tiếp xuống đĩa mà không dùng browser nhúng."""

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
            completed_at = self._download_with_provider_throttle(output_path, started_at)
        except Exception as exc:
            output_path.unlink(missing_ok=True)
            message = f"{self.request.beat}: lỗi tải trực tiếp: {exc}"
            self._write_log("ERROR", message)
            self.download_finished.emit(AcceleratedDownloadResult(False, message))
            return

        # Không tính cooldown sau download vào thời gian và tốc độ tải thực tế.
        elapsed = max(0.001, completed_at - started_at)
        size = output_path.stat().st_size if output_path.is_file() else 0
        if size <= 0:
            message = f"{self.request.beat}: lỗi tải trực tiếp: file rỗng"
            self._write_log("ERROR", message)
            self.download_finished.emit(AcceleratedDownloadResult(False, message, elapsed_seconds=elapsed))
            return

        average_speed = size / elapsed
        message = (
            f"{self.request.beat}: tải xong | engine=direct | "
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

    def _download_with_provider_throttle(self, output_path, started_at: float) -> float:
        """Tuần tự hoá Wikimedia và nghỉ 1–3 giây sau khi tải xong."""
        if not _is_wikimedia_url(self.request.url):
            self._download_with_retries(output_path, started_at)
            return time.monotonic()

        # Giữ lock suốt lúc tải và cooldown để lượt Wikimedia kế tiếp không thể
        # bắt đầu trước khi file hiện tại tải xong rồi nghỉ đủ thời gian.
        with WIKIMEDIA_REQUEST_LOCK:
            self._download_with_retries(output_path, started_at)
            completed_at = time.monotonic()
            delay = random.uniform(
                WIKIMEDIA_POST_DOWNLOAD_DELAY_MIN_SECONDS,
                WIKIMEDIA_POST_DOWNLOAD_DELAY_MAX_SECONDS,
            )
            self._write_log(
                "INFO",
                f"{self.request.beat}: Wikimedia nghỉ {delay:.1f}s trước lượt tải tiếp theo",
            )
            time.sleep(delay)
            return completed_at

    def _download_with_retries(self, output_path, started_at: float) -> None:
        """Retry HTTP 429 cho direct download."""
        for attempt in range(1, HTTP_429_MAX_ATTEMPTS + 1):
            if self._cancelled:
                raise RuntimeError("download_cancelled")
            try:
                self._download_once(output_path, started_at)
                return
            except HTTPError as exc:
                output_path.unlink(missing_ok=True)
                if exc.code != 429 or attempt >= HTTP_429_MAX_ATTEMPTS:
                    raise
                delay = _retry_after_seconds(exc, attempt)
                self._write_log(
                    "WARN",
                    f"{self.request.beat}: HTTP 429, chờ {delay:.0f}s rồi thử lại "
                    f"({attempt + 1}/{HTTP_429_MAX_ATTEMPTS})",
                )
                _sleep_cancelable(delay, lambda: self._cancelled)

    def _download_once(self, output_path, started_at: float) -> None:
        request = Request(self.request.url, headers=self._headers())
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
            self.progress.emit(f"{self.request.beat}: đang tải | engine=direct | {percent}%")

    def _write_log(self, level: str, message: str) -> None:
        if self.logger:
            self.logger.write(level, message)


def _safe_int(value: object) -> int:
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError):
        return 0


def _is_wikimedia_url(url: str) -> bool:
    host = urlsplit(str(url or "")).netloc.lower()
    return host == "wikimedia.org" or host.endswith(".wikimedia.org")


def _retry_after_seconds(exc: HTTPError, attempt: int) -> float:
    raw = exc.headers.get("Retry-After", "") if exc.headers else ""
    try:
        retry_after = float(raw)
    except (TypeError, ValueError):
        retry_after = 0.0
    return max(retry_after, float(5 * attempt))


def _sleep_cancelable(seconds: float, is_cancelled) -> None:
    deadline = time.monotonic() + max(0.0, seconds)
    while time.monotonic() < deadline:
        if is_cancelled():
            raise RuntimeError("download_cancelled")
        time.sleep(min(0.25, deadline - time.monotonic()))
