"""Đảm bảo app không bao giờ để lại process cũ chạy ngầm.

- Khi mở app: kill process app lần trước nếu nó vẫn còn sống (treo khi đóng, mất cửa sổ...),
  để giải phóng cổng WebSocket, profile browser và kết nối của extension.
- Khi đóng app: bật watchdog ép process thoát nếu dọn dẹp bị treo quá lâu.
"""

from __future__ import annotations

import ctypes
import json
import os
import signal
import subprocess
import sys
import threading
import time
from ctypes import wintypes

from app.paths import user_data_dir

PID_FILE_NAME = "app_instance.json"
EXIT_WATCHDOG_SECONDS = 10.0
KILL_WAIT_SECONDS = 5.0

_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_STILL_ACTIVE = 259
_CREATE_NO_WINDOW = 0x08000000

_watchdog_lock = threading.Lock()
_watchdog_started = False


def _kernel32():
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
    kernel32.GetProcessTimes.restype = wintypes.BOOL
    kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    kernel32.GetExitCodeProcess.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL
    return kernel32


def _process_creation_time(pid: int) -> int | str | None:
    """Thời điểm tạo process còn sống; None nếu process không tồn tại hoặc đã thoát."""
    if sys.platform != "win32":
        # macOS/BSD `ps` hỗ trợ lstart ổn định trong suốt vòng đời process. Lưu cả
        # chuỗi này cùng PID để không gửi signal nhầm nếu hệ điều hành tái sử dụng PID.
        try:
            result = subprocess.run(
                ["ps", "-o", "lstart=", "-p", str(pid)],
                capture_output=True,
                text=True,
                timeout=2,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            return None
        created = result.stdout.strip()
        return created or None
    kernel32 = _kernel32()
    handle = kernel32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return None
    try:
        exit_code = wintypes.DWORD()
        if not kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)) or exit_code.value != _STILL_ACTIVE:
            return None
        times = [wintypes.FILETIME() for _ in range(4)]
        if not kernel32.GetProcessTimes(handle, *(ctypes.byref(t) for t in times)):
            return None
        created = times[0]
        return (created.dwHighDateTime << 32) | created.dwLowDateTime
    finally:
        kernel32.CloseHandle(handle)


def kill_previous_instance() -> bool:
    """Kill process app lần trước nếu còn sống. Trả về True nếu đã kill."""
    try:
        data = json.loads((user_data_dir() / PID_FILE_NAME).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    pid = data.get("pid") if isinstance(data, dict) else None
    created = data.get("created") if isinstance(data, dict) else None
    if not isinstance(pid, int) or pid == os.getpid() or created is None:
        return False
    # So khớp cả thời điểm tạo để không kill nhầm process khác được cấp lại cùng PID.
    if _process_creation_time(pid) != created:
        return False

    if sys.platform == "win32":
        # /T kill luôn process con (QtWebEngineProcess); launcher của venv tự thoát theo.
        subprocess.run(
            ["taskkill", "/PID", str(pid), "/T", "/F"],
            capture_output=True,
            creationflags=_CREATE_NO_WINDOW,
            timeout=KILL_WAIT_SECONDS,
            check=False,
        )
    else:
        try:
            os.kill(pid, signal.SIGTERM)
        except (ProcessLookupError, PermissionError):
            return False
    deadline = time.monotonic() + KILL_WAIT_SECONDS
    while time.monotonic() < deadline and _process_creation_time(pid) == created:
        time.sleep(0.1)
    if sys.platform != "win32" and _process_creation_time(pid) == created:
        try:
            os.kill(pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
    return True


def record_current_instance() -> None:
    """Ghi PID của process hiện tại để lần mở sau dọn được nếu nó còn sót lại."""
    created = _process_creation_time(os.getpid())
    if created is None:
        return
    try:
        (user_data_dir() / PID_FILE_NAME).write_text(
            json.dumps({"pid": os.getpid(), "created": created}), encoding="utf-8"
        )
    except OSError:
        pass


def start_exit_watchdog(timeout: float = EXIT_WATCHDOG_SECONDS) -> None:
    """Ép process thoát sau `timeout` giây nếu quá trình đóng app bị treo."""
    global _watchdog_started
    with _watchdog_lock:
        if _watchdog_started:
            return
        _watchdog_started = True
    timer = threading.Timer(timeout, os._exit, args=(1,))
    timer.daemon = True
    timer.start()
