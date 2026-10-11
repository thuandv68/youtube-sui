"""Downloader tăng tốc bằng aria2c."""

from __future__ import annotations

import hashlib
import re
import shutil
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from PySide6.QtCore import QObject, QProcess, QProcessEnvironment, Signal

from app.paths import portable_root
from infrastructure.downloads.download_logger import DownloadLogger


ARIA2_CONNECTIONS = 4
ARIA2_SPLIT = 4
ARIA2_MIN_SPLIT_SIZE = "1M"
# Một số host (pixabay.com) đứng sau Cloudflare và coi nhiều kết nối song song
# từ cùng 1 IP là bot -> trả 429 (aria2c thoát với exit code 22). Với các host đó
# phải tải bằng đúng 1 kết nối.
ARIA2_SINGLE_CONNECTION = 1
PROGRESS_LOG_INTERVAL_SECONDS = 2.0


@dataclass(frozen=True)
class AcceleratedDownloadRequest:
    """Thông tin cần thiết để aria2c tải một file."""

    beat: str
    title: str
    url: str
    output_dir: Path
    filename: str
    detail_url: str
    proxy_url: str = ""
    user_agent: str = ""
    # Số kết nối song song tối đa tới host; hạ xuống 1 cho host chặn burst.
    max_connections: int = ARIA2_CONNECTIONS


@dataclass(frozen=True)
class AcceleratedDownloadResult:
    """Kết quả tải bằng aria2c."""

    success: bool
    message: str
    elapsed_seconds: float = 0.0
    size_bytes: int = 0
    average_speed_bytes: float = 0.0
    exit_code: int | None = None


@dataclass(frozen=True)
class AcceleratedDownloadProgress:
    """Tiến trình tải của aria2c, dùng để cập nhật UI gọn trong queue."""

    beat: str
    percent: int
    speed_bytes_per_second: float = 0.0
    downloaded_bytes: int = 0
    total_bytes: int = 0


class AcceleratedDownloader(QObject):
    """Chạy aria2c bằng QProcess và phát progress về DownloadRunner."""

    progress = Signal(str)
    progress_detail = Signal(object)
    finished = Signal(object)

    def __init__(self, logger: DownloadLogger | None = None, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.logger = logger
        self.process: QProcess | None = None
        self.request: AcceleratedDownloadRequest | None = None
        self.aria2_path = resolve_aria2c_path()
        self.started_at = 0.0
        self.last_progress_log_at = 0.0
        self.last_progress_percent = -1
        self.stderr_tail: list[str] = []

    def is_available(self) -> bool:
        """Kiểm tra aria2c có sẵn để dùng hay không."""
        return bool(self.aria2_path)

    def start(self, request: AcceleratedDownloadRequest) -> tuple[bool, str]:
        """Bắt đầu download bằng aria2c."""
        if not self.aria2_path:
            return False, "aria2c_not_found"
        if self.process and self.process.state() != QProcess.ProcessState.NotRunning:
            return False, "aria2c_process_is_running"

        request.output_dir.mkdir(parents=True, exist_ok=True)
        self.request = request
        self.started_at = time.monotonic()
        self.last_progress_log_at = 0.0
        self.last_progress_percent = -1
        self.stderr_tail = []

        args = self._build_args(request)
        self._write_log("INFO", self._start_log_message(request, args))

        process = QProcess(self)
        process.setProgram(str(self.aria2_path))
        process.setArguments(args)
        process.setProcessEnvironment(clean_process_environment())
        process.setProcessChannelMode(QProcess.ProcessChannelMode.SeparateChannels)
        process.readyReadStandardOutput.connect(self._handle_stdout)
        process.readyReadStandardError.connect(self._handle_stderr)
        process.finished.connect(self._handle_finished)
        process.errorOccurred.connect(self._handle_error)
        self.process = process
        process.start()

        if not process.waitForStarted(3000):
            reason = process.errorString() or "aria2c_start_failed"
            self._write_log("ERROR", f"{request.beat}: không start được aria2c: {reason}")
            self.process = None
            self.request = None
            return False, reason

        return True, ""

    def cancel(self) -> None:
        """Dừng process aria2c nếu đang chạy."""
        if self.process and self.process.state() != QProcess.ProcessState.NotRunning:
            self.process.kill()
            self.process.waitForFinished(3000)

    def _build_args(self, request: AcceleratedDownloadRequest) -> list[str]:
        connections = max(1, int(request.max_connections or ARIA2_CONNECTIONS))
        args = [
            f"--dir={request.output_dir}",
            f"--out={request.filename}",
            f"--split={connections}",
            f"--max-connection-per-server={connections}",
            f"--min-split-size={ARIA2_MIN_SPLIT_SIZE}",
            "--continue=true",
            "--allow-overwrite=true",
            "--auto-file-renaming=false",
            "--file-allocation=none",
            "--summary-interval=1",
            "--console-log-level=notice",
            # Host chặn burst: retry ngay sau 429 chỉ làm block nặng thêm.
            f"--max-tries={1 if connections <= 1 else 2}",
            "--retry-wait=2",
            "--connect-timeout=30",
            "--timeout=60",
            f"--referer={request.detail_url}",
        ]
        if request.user_agent:
            args.append(f"--user-agent={request.user_agent}")
        if request.proxy_url:
            args.append(f"--all-proxy={request.proxy_url}")
        args.append(request.url)
        return args

    def _handle_stdout(self) -> None:
        if not self.process or not self.request:
            return
        text = bytes(self.process.readAllStandardOutput()).decode("utf-8", errors="replace")
        self._consume_progress_text(text)

    def _handle_stderr(self) -> None:
        if not self.process or not self.request:
            return
        text = bytes(self.process.readAllStandardError()).decode("utf-8", errors="replace")
        for line in _clean_process_lines(text):
            self.stderr_tail.append(line)
            self.stderr_tail = self.stderr_tail[-8:]
            self._write_log("ARIA2ERR", f"{self.request.beat}: {line}")

    def _handle_error(self, _error: QProcess.ProcessError) -> None:
        if not self.request:
            return
        message = self.process.errorString() if self.process else "aria2c_process_error"
        self._write_log("ERROR", f"{self.request.beat}: lỗi process aria2c: {message}")

    def _handle_finished(self, exit_code: int, _exit_status: QProcess.ExitStatus) -> None:
        request = self.request
        if not request:
            return

        elapsed = max(0.001, time.monotonic() - self.started_at)
        output_path = request.output_dir / request.filename
        size = output_path.stat().st_size if output_path.is_file() else 0
        average_speed = size / elapsed if size else 0.0

        if exit_code == 0 and size > 0:
            message = (
                f"{request.beat}: tải xong | engine=aria2c | "
                f"avg={format_speed(average_speed)} | size={format_bytes(size)} | time={elapsed:.1f}s"
            )
            self._write_log("SUCCESS", message)
            self.finished.emit(
                AcceleratedDownloadResult(
                    success=True,
                    message=message,
                    elapsed_seconds=elapsed,
                    size_bytes=size,
                    average_speed_bytes=average_speed,
                    exit_code=exit_code,
                )
            )
        else:
            tail = " | ".join(self.stderr_tail[-3:]) if self.stderr_tail else "không có stderr"
            message = f"{request.beat}: aria2c lỗi exit_code={exit_code}; {tail}"
            self._write_log("ERROR", message)
            self.finished.emit(
                AcceleratedDownloadResult(
                    success=False,
                    message=message,
                    elapsed_seconds=elapsed,
                    size_bytes=size,
                    average_speed_bytes=average_speed,
                    exit_code=exit_code,
                )
            )

        self.process = None
        self.request = None

    def _consume_progress_text(self, text: str) -> None:
        request = self.request
        if not request:
            return
        for line in _clean_process_lines(text):
            progress = parse_aria2_progress(line)
            if not progress:
                self._write_log("ARIA2", f"{request.beat}: {line}")
                continue

            percent, speed, downloaded, total = progress
            now = time.monotonic()
            should_log = (
                now - self.last_progress_log_at >= PROGRESS_LOG_INTERVAL_SECONDS
                or percent >= self.last_progress_percent + 10
                or percent == 100
            )
            detail = AcceleratedDownloadProgress(
                beat=request.beat,
                percent=percent,
                speed_bytes_per_second=parse_size_to_bytes(speed),
                downloaded_bytes=int(parse_size_to_bytes(downloaded)),
                total_bytes=int(parse_size_to_bytes(total)),
            )
            self.progress_detail.emit(detail)
            if not should_log:
                continue

            self.last_progress_log_at = now
            self.last_progress_percent = max(self.last_progress_percent, percent)
            message = (
                f"{request.beat}: đang tải | speed={speed} | {percent}%"
                f"{f' | {downloaded}/{total}' if downloaded and total else ''}"
            )
            self._write_log("PROGRESS", message)
            self.progress.emit(message)

    def _start_log_message(self, request: AcceleratedDownloadRequest, args: list[str]) -> str:
        safe_args = [arg if not arg.startswith("http") else "<download_url>" for arg in args]
        return (
            f"{request.beat}: tải tăng tốc | engine=aria2c | conn={ARIA2_CONNECTIONS} | "
            f"proxy={'on' if request.proxy_url else 'off'} | file={request.filename} | "
            f"detail_url={request.detail_url} | download_url={summarize_url(request.url)} | "
            f"aria2c={self.aria2_path} | args={' '.join(safe_args)}"
        )

    def _write_log(self, level: str, message: str) -> None:
        if self.logger:
            self.logger.write(level, message)


def resolve_aria2c_path() -> Path | None:
    """Tìm aria2c trong PATH hoặc cạnh app."""
    executable_name = "aria2c.exe" if sys.platform == "win32" else "aria2c"
    candidates = [
        shutil.which("aria2c"),
        str(portable_root() / "bin" / executable_name),
        str(portable_root() / executable_name),
    ]
    if sys.platform == "darwin":
        # Finder không luôn kế thừa PATH của shell, nên kiểm tra cả hai prefix
        # Homebrew phổ biến (Apple Silicon và Intel).
        candidates.extend(("/opt/homebrew/bin/aria2c", "/usr/local/bin/aria2c"))
    for candidate in candidates:
        if not candidate:
            continue
        path = Path(candidate)
        if path.is_file():
            return path
    return None


def clean_process_environment() -> QProcessEnvironment:
    """Tạo environment sạch để aria2c không tự dùng proxy ngoài app."""
    environment = QProcessEnvironment.systemEnvironment()
    for name in (
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "ALL_PROXY",
        "NO_PROXY",
        "http_proxy",
        "https_proxy",
        "all_proxy",
        "no_proxy",
    ):
        environment.remove(name)
    return environment


def parse_aria2_progress(line: str) -> tuple[int, str, str, str] | None:
    """Parse một dòng progress phổ biến của aria2c."""
    if "DL:" not in line and "%" not in line:
        return None

    percent_match = re.search(r"\((\d{1,3})%\)", line)
    speed_match = re.search(r"\bDL:([^\s\]]+)", line)
    size_match = re.search(r"([\d.]+[KMGTP]?i?B)/([\d.]+[KMGTP]?i?B)", line)
    if not percent_match and not speed_match:
        return None

    percent = int(percent_match.group(1)) if percent_match else 0
    speed = speed_match.group(1) if speed_match else "-"
    downloaded = size_match.group(1) if size_match else ""
    total = size_match.group(2) if size_match else ""
    return min(100, max(0, percent)), speed, downloaded, total


def parse_size_to_bytes(value: str) -> float:
    """Parse size/speed dạng 12MiB, 8.5MB, 900KiB thành bytes."""
    text = (value or "").strip()
    match = re.match(r"^([\d.]+)\s*([KMGTP]?i?B|[KMGTP]?B|B)?$", text, re.IGNORECASE)
    if not match:
        return 0.0
    try:
        number = float(match.group(1))
    except ValueError:
        return 0.0
    unit = (match.group(2) or "B").upper()
    normalized = unit.replace("IB", "B")
    multipliers = {
        "B": 1,
        "KB": 1024,
        "MB": 1024**2,
        "GB": 1024**3,
        "TB": 1024**4,
        "PB": 1024**5,
    }
    return number * multipliers.get(normalized, 1)


def summarize_url(url: str) -> str:
    """Log URL dạng an toàn, không ghi token query."""
    parsed = urlsplit(url)
    digest = hashlib.sha256(url.encode("utf-8", errors="ignore")).hexdigest()[:12]
    path = parsed.path.rsplit("/", 1)[-1] or parsed.path[:60]
    return f"host={parsed.netloc}, path={path}, query_len={len(parsed.query)}, hash={digest}"


def format_bytes(value: float) -> str:
    units = ["B", "KB", "MB", "GB", "TB"]
    number = float(value)
    for unit in units:
        if number < 1024 or unit == units[-1]:
            return f"{number:.1f} {unit}" if unit != "B" else f"{int(number)} B"
        number /= 1024
    return f"{number:.1f} TB"


def format_speed(bytes_per_second: float) -> str:
    return f"{format_bytes(bytes_per_second)}/s"


def _clean_process_lines(text: str) -> list[str]:
    normalized = text.replace("\r", "\n")
    return [line.strip() for line in normalized.splitlines() if line.strip()]
