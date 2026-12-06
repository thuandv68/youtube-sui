"""Log chẩn đoán "heartbeat": mỗi vài giây ghi RAM/handle/process con và độ trễ luồng GUI.

Dùng để biết lần app tắt đột ngột là crash hay treo, và lúc đó tài nguyên có bất thường không:
- Thread nền ghi log, nên GUI bị treo thì log vẫn chạy và cột `gui_lag` tăng dần.
- Process chết đột ngột thì log dừng và file không có dòng `EXIT` ở cuối.
- Lần mở app sau ghi lại phiên trước kết thúc bất thường (dòng cuối cùng trước khi chết).

File ở data/logs/heartbeat/, mỗi giờ một file; file cũ hơn 24 giờ tự xóa.
"""

from __future__ import annotations

import atexit
import ctypes
import os
import platform
import sys
import threading
import time
from ctypes import wintypes
from datetime import datetime
from pathlib import Path

from app.paths import user_data_dir

INTERVAL_SEC = 10.0
GUI_TICK_MS = 1000
KEEP_SECONDS = 24 * 3600
EXIT_MARK = "EXIT"

_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_PROCESS_VM_READ = 0x0010
_TH32CS_SNAPPROCESS = 0x00000002
_INVALID_HANDLE = ctypes.c_void_p(-1).value


def heartbeat_log_dir() -> Path:
    path = user_data_dir() / "logs" / "heartbeat"
    path.mkdir(parents=True, exist_ok=True)
    return path


# ---------- Win32 ----------


class _MemCounters(ctypes.Structure):
    _fields_ = [
        ("cb", wintypes.DWORD),
        ("PageFaultCount", wintypes.DWORD),
        ("PeakWorkingSetSize", ctypes.c_size_t),
        ("WorkingSetSize", ctypes.c_size_t),
        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
        ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
        ("PagefileUsage", ctypes.c_size_t),
        ("PeakPagefileUsage", ctypes.c_size_t),
        ("PrivateUsage", ctypes.c_size_t),
    ]


class _MemStatus(ctypes.Structure):
    _fields_ = [
        ("dwLength", wintypes.DWORD),
        ("dwMemoryLoad", wintypes.DWORD),
        ("ullTotalPhys", ctypes.c_uint64),
        ("ullAvailPhys", ctypes.c_uint64),
        ("ullTotalPageFile", ctypes.c_uint64),
        ("ullAvailPageFile", ctypes.c_uint64),
        ("ullTotalVirtual", ctypes.c_uint64),
        ("ullAvailVirtual", ctypes.c_uint64),
        ("ullAvailExtendedVirtual", ctypes.c_uint64),
    ]


class _ProcEntry(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("cntUsage", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD),
        ("th32DefaultHeapID", ctypes.c_size_t),
        ("th32ModuleID", wintypes.DWORD),
        ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD),
        ("pcPriClassBase", wintypes.LONG),
        ("dwFlags", wintypes.DWORD),
        ("szExeFile", wintypes.WCHAR * 260),
    ]


class _Win32:
    def __init__(self) -> None:
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        u32 = ctypes.WinDLL("user32", use_last_error=True)
        k32.GetCurrentProcess.restype = wintypes.HANDLE
        k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k32.OpenProcess.restype = wintypes.HANDLE
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        k32.K32GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(_MemCounters), wintypes.DWORD]
        k32.K32GetProcessMemoryInfo.restype = wintypes.BOOL
        k32.GetProcessHandleCount.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        k32.GlobalMemoryStatusEx.argtypes = [ctypes.POINTER(_MemStatus)]
        k32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
        k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
        k32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_ProcEntry)]
        k32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_ProcEntry)]
        u32.GetGuiResources.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        u32.GetGuiResources.restype = wintypes.DWORD
        self.k32 = k32
        self.u32 = u32
        self.me = k32.GetCurrentProcess()

    def mem(self, handle) -> _MemCounters | None:
        counters = _MemCounters()
        counters.cb = ctypes.sizeof(counters)
        if self.k32.K32GetProcessMemoryInfo(handle, ctypes.byref(counters), counters.cb):
            return counters
        return None

    def handles(self) -> int:
        count = wintypes.DWORD()
        self.k32.GetProcessHandleCount(self.me, ctypes.byref(count))
        return count.value

    def gui_objects(self) -> tuple[int, int]:
        return self.u32.GetGuiResources(self.me, 0), self.u32.GetGuiResources(self.me, 1)

    def system(self) -> _MemStatus:
        status = _MemStatus()
        status.dwLength = ctypes.sizeof(status)
        self.k32.GlobalMemoryStatusEx(ctypes.byref(status))
        return status

    def processes(self) -> list[tuple[int, int, int, str]]:
        """[(pid, parent_pid, threads, exe)] của toàn hệ thống."""
        snap = self.k32.CreateToolhelp32Snapshot(_TH32CS_SNAPPROCESS, 0)
        if not snap or snap == _INVALID_HANDLE:
            return []
        result = []
        try:
            entry = _ProcEntry()
            entry.dwSize = ctypes.sizeof(entry)
            ok = self.k32.Process32FirstW(snap, ctypes.byref(entry))
            while ok:
                result.append((entry.th32ProcessID, entry.th32ParentProcessID, entry.cntThreads, entry.szExeFile))
                ok = self.k32.Process32NextW(snap, ctypes.byref(entry))
        finally:
            self.k32.CloseHandle(snap)
        return result

    def child_memory(self, pid: int) -> int:
        handle = self.k32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION | _PROCESS_VM_READ, False, pid)
        if not handle:
            return 0
        try:
            counters = self.mem(handle)
            return counters.PrivateUsage if counters else 0
        finally:
            self.k32.CloseHandle(handle)


def _mb(value: int) -> int:
    return int(value / (1024 * 1024))


# ---------- logger ----------


class HeartbeatLogger:
    def __init__(self, folder: Path | None = None, interval: float = INTERVAL_SEC) -> None:
        self.folder = folder or heartbeat_log_dir()
        self.interval = interval
        self.pid = os.getpid()
        self._win = _Win32() if sys.platform == "win32" else None
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._gui_tick = time.monotonic()
        self._path: Path | None = None
        self._hour = ""
        self._thread: threading.Thread | None = None

    # Gọi từ QTimer trên luồng GUI.
    def gui_tick(self) -> None:
        self._gui_tick = time.monotonic()

    def start(self) -> None:
        self.cleanup()
        previous = self._last_previous_line()
        self._rotate()
        self.write(
            "START",
            f"pid={self.pid} exe={sys.executable} python={platform.python_version()} os={platform.platform()}",
        )
        if previous:
            self.write("PREV", f"phiên trước kết thúc bất thường, dòng cuối: {previous}")
        self._thread = threading.Thread(target=self._loop, name="DiagHeartbeat", daemon=True)
        self._thread.start()
        atexit.register(self.stop)

    def stop(self) -> None:
        if self._stop.is_set():
            return
        self._stop.set()
        self.write(EXIT_MARK, "app thoát bình thường")

    def write(self, level: str, message: str) -> None:
        line = f"{datetime.now():%Y-%m-%d %H:%M:%S} {level:<6} {message}\n"
        with self._lock:
            if self._path is None:
                return
            try:
                with self._path.open("a", encoding="utf-8") as handle:
                    handle.write(line)
            except OSError:
                pass

    def cleanup(self) -> None:
        """Xóa log heartbeat cũ hơn KEEP_SECONDS."""
        limit = time.time() - KEEP_SECONDS
        for path in self.folder.glob("heartbeat_*.log"):
            try:
                if path.stat().st_mtime < limit:
                    path.unlink()
            except OSError:
                continue

    def sample(self) -> str:
        lag = time.monotonic() - self._gui_tick
        parts = [f"gui_lag={lag:.1f}s", f"py_threads={threading.active_count()}"]
        win = self._win
        if win is not None:
            try:
                mem = win.mem(win.me)
                if mem:
                    parts.append(
                        f"ws={_mb(mem.WorkingSetSize)}MB private={_mb(mem.PrivateUsage)}MB "
                        f"peak_ws={_mb(mem.PeakWorkingSetSize)}MB"
                    )
                gdi, user = win.gui_objects()
                parts.append(f"handles={win.handles()} gdi={gdi} user={user}")
                procs = win.processes()
                mine = next((p for p in procs if p[0] == self.pid), None)
                if mine:
                    parts.append(f"os_threads={mine[2]}")
                children = [p for p in procs if p[1] == self.pid]
                child_mb = _mb(sum(win.child_memory(p[0]) for p in children))
                parts.append(f"children={len(children)} children_private={child_mb}MB")
                status = win.system()
                parts.append(
                    f"sys_load={status.dwMemoryLoad}% sys_free={_mb(status.ullAvailPhys)}MB "
                    f"commit_free={_mb(status.ullAvailPageFile)}MB"
                )
            except Exception as exc:  # noqa: BLE001 - log chẩn đoán không được làm app lỗi
                parts.append(f"sample_error={exc!r}")
        return " ".join(parts)

    def _loop(self) -> None:
        while not self._stop.wait(self.interval):
            try:
                hour = f"{datetime.now():%Y%m%d_%H}"
                if hour != self._hour:
                    self._rotate()
                    self.cleanup()
                self.write("BEAT", self.sample())
            except Exception:  # noqa: BLE001
                continue

    def _rotate(self) -> None:
        with self._lock:
            self._hour = f"{datetime.now():%Y%m%d_%H}"
            self._path = self.folder / f"heartbeat_{self._hour}_{self.pid}.log"

    def _last_previous_line(self) -> str:
        """Dòng cuối của phiên trước nếu phiên đó không kết thúc bằng EXIT."""
        logs = sorted(self.folder.glob("heartbeat_*.log"), key=lambda p: p.stat().st_mtime, reverse=True)
        for path in logs:
            if path.name.endswith(f"_{self.pid}.log"):
                continue
            try:
                lines = path.read_text(encoding="utf-8").splitlines()
            except OSError:
                return ""
            if not lines:
                continue
            last = lines[-1]
            return "" if last.split()[2:3] == [EXIT_MARK] else f"{path.name}: {last}"
        return ""


_logger: HeartbeatLogger | None = None


def start_heartbeat() -> HeartbeatLogger | None:
    """Bật heartbeat (gọi sớm nhất có thể khi app khởi động)."""
    global _logger
    if _logger is not None:
        return _logger
    try:
        _logger = HeartbeatLogger()
        _logger.start()
    except Exception:  # noqa: BLE001
        _logger = None
    return _logger


def attach_gui_tick(app) -> None:
    """Gắn QTimer trên luồng GUI để đo độ trễ (gọi sau khi tạo QApplication)."""
    if _logger is None:
        return
    from PySide6.QtCore import QTimer

    timer = QTimer(app)
    timer.setInterval(GUI_TICK_MS)
    timer.timeout.connect(_logger.gui_tick)
    timer.start()
    app.aboutToQuit.connect(lambda: _logger.write("QUIT", "QApplication.aboutToQuit"))
