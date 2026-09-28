"""Client gọi tool "YTS Bridge" chạy trong Google Flow.

Chỉ code chạy trong mini-app của Flow mới gọi được Flow SDK. App mở URL tool (mode=VIEW)
trên một QWebEnginePage ẩn dùng chung profile đăng nhập Google Flow, tìm frame có
`window.ytsBridge` rồi chạy JavaScript vào frame đó (QWebEngineFrame.runJavaScript).
Bridge trả kết quả đồng bộ dạng { ok, code, message, data }; việc tạo video chạy nền
trong tool nên app dùng mô hình start → poll → readChunk → release.
"""

from __future__ import annotations

import json
import time
from typing import Any, Callable

from PySide6.QtCore import QObject, QTimer, QUrl, Signal
from PySide6.QtWebEngineCore import QWebEngineFrame, QWebEnginePage, QWebEngineProfile

BRIDGE_IDLE = "idle"
BRIDGE_LOADING = "loading"
BRIDGE_READY = "ready"
BRIDGE_NOT_LOGGED_IN = "not_logged_in"
BRIDGE_ERROR = "error"

SUPPORTED_MAJOR_VERSION = "1"
REQUIRED_METHODS = ("ping", "startVideo", "getStatus", "listJobs", "readChunk", "release")
FIND_TIMEOUT_SEC = 60
FIND_INTERVAL_MS = 2000
CALL_TIMEOUT_MS = 15000

BridgeCallback = Callable[[dict[str, Any] | None, str], None]

_PROBE_JS = r"""
(() => {
  try {
    const b = window.ytsBridge;
    if (!b || typeof b !== "object") return JSON.stringify({ has: false });
    return JSON.stringify({ has: true, version: String(b.version ?? ""), keys: Object.keys(b) });
  } catch (e) {
    return JSON.stringify({ has: false, error: String(e) });
  }
})()
"""


def _wrap_call(expr: str) -> str:
    """Bọc lời gọi bridge để không bao giờ throw ra Qt và phát hiện kết quả là Promise."""
    return (
        "(() => { const b = window.ytsBridge;"
        " if (!b) return JSON.stringify({ __error: 'ytsBridge missing' });"
        f" try {{ const r = {expr};"
        " if (r && typeof r.then === 'function') return JSON.stringify({ __error: 'bridge returned Promise' });"
        " return JSON.stringify({ result: r });"
        " } catch (e) { return JSON.stringify({ __error: String(e && e.name) + ': ' + String(e && e.message) }); } })()"
    )


class FlowBridgeClient(QObject):
    """Quản lý trang tool YTS Bridge và các lời gọi vào bridge."""

    state_changed = Signal(str, str)
    # Trang tool bị tải lại/crash khi đang sẵn sàng: mọi job đang chạy trong tool đã mất.
    page_reset = Signal(str)

    def __init__(self, profile: QWebEngineProfile, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.page = QWebEnginePage(profile, self)
        # Trang không gắn view: đánh dấu visible để Chromium không throttle timer của SDK.
        self.page.setVisible(True)
        self.page.loadStarted.connect(self._on_load_started)
        self.page.loadFinished.connect(self._on_load_finished)
        self.page.renderProcessTerminated.connect(self._on_render_terminated)
        self.state = BRIDGE_IDLE
        self.message = ""
        self.version = ""
        self.tool_url = ""
        self._frame: QWebEngineFrame | None = None
        self._find_deadline = 0.0
        self._find_round = 0
        self._probing = False
        self._ready_waiters: list[Callable[[bool, str], None]] = []

    # ---------- vòng đời trang ----------

    def ensure_ready(self, tool_url: str, callback: Callable[[bool, str], None]) -> None:
        """Gọi callback(ok, message) khi bridge sẵn sàng; tự mở lại URL nếu cần."""
        if self.state == BRIDGE_READY and tool_url == self.tool_url and self._frame is not None:
            callback(True, self.message)
            return
        self._ready_waiters.append(callback)
        if self.state == BRIDGE_LOADING and tool_url == self.tool_url:
            return
        self.load(tool_url)

    def load(self, tool_url: str) -> None:
        self.tool_url = tool_url
        self._frame = None
        self._probing = False
        self._set_state(BRIDGE_LOADING, "Đang mở tool YTS Bridge...")
        self.page.load(QUrl(tool_url))

    def _on_load_started(self) -> None:
        if self.state == BRIDGE_READY:
            self._frame = None
            self._set_state(BRIDGE_LOADING, "Trang tool đang tải lại...")
            self.page_reset.emit("Trang tool YTS Bridge bị tải lại")

    def _on_render_terminated(self, status, code: int) -> None:
        del status
        was_ready = self.state == BRIDGE_READY
        self._frame = None
        self._set_state(BRIDGE_ERROR, f"Trang tool bị dừng (mã {code})")
        if was_ready:
            self.page_reset.emit("Trang tool YTS Bridge bị dừng")
        self._resolve_waiters(False, self.message)

    def _on_load_finished(self, ok: bool) -> None:
        if self.state != BRIDGE_LOADING:
            return
        url = self.page.url().toString()
        if "accounts.google.com" in url:
            self._set_state(BRIDGE_NOT_LOGGED_IN, "Chưa đăng nhập Google Flow")
            self._resolve_waiters(False, self.message)
            return
        if not ok:
            self._set_state(BRIDGE_ERROR, "Không mở được trang tool YTS Bridge")
            self._resolve_waiters(False, self.message)
            return
        if self._probing:
            return
        self._probing = True
        self._find_deadline = time.monotonic() + FIND_TIMEOUT_SEC
        QTimer.singleShot(FIND_INTERVAL_MS, self._probe_frames)

    # ---------- tìm frame có bridge ----------

    def _all_frames(self) -> list[QWebEngineFrame]:
        frames: list[QWebEngineFrame] = []

        def walk(frame: QWebEngineFrame) -> None:
            frames.append(frame)
            for child in frame.children():
                walk(child)

        walk(self.page.mainFrame())
        return frames

    def _probe_frames(self) -> None:
        if self.state != BRIDGE_LOADING:
            self._probing = False
            return
        self._find_round += 1
        round_id = self._find_round
        frames = [f for f in self._all_frames() if f.isValid()]
        pending = {"n": len(frames), "found": False}

        def on_result(frame: QWebEngineFrame, raw: Any) -> None:
            if round_id != self._find_round:
                return
            pending["n"] -= 1
            info = _loads(raw)
            if not pending["found"] and info.get("has"):
                pending["found"] = True
                self._on_bridge_found(frame, info)
                return
            if pending["n"] == 0 and not pending["found"]:
                self._retry_probe()

        if not frames:
            self._retry_probe()
            return
        for frame in frames:
            self._run(frame, _PROBE_JS, lambda raw, frame=frame: on_result(frame, raw), timeout_ms=5000)

    def _retry_probe(self) -> None:
        if time.monotonic() >= self._find_deadline:
            self._probing = False
            self._set_state(BRIDGE_ERROR, "Không tìm thấy YTS Bridge trong trang tool (kiểm tra URL tool)")
            self._resolve_waiters(False, self.message)
            return
        QTimer.singleShot(FIND_INTERVAL_MS, self._probe_frames)

    def _on_bridge_found(self, frame: QWebEngineFrame, info: dict[str, Any]) -> None:
        self._probing = False
        version = str(info.get("version") or "")
        keys = set(info.get("keys") or [])
        missing = [name for name in REQUIRED_METHODS if name not in keys]
        if version.split(".")[0] != SUPPORTED_MAJOR_VERSION or missing:
            detail = f"version {version or '?'}" + (f", thiếu {', '.join(missing)}" if missing else "")
            self._set_state(BRIDGE_ERROR, f"YTS Bridge không tương thích ({detail})")
            self._resolve_waiters(False, self.message)
            return
        self._frame = frame
        self.version = version
        self._set_state(BRIDGE_READY, f"YTS Bridge v{version} sẵn sàng")
        self._resolve_waiters(True, self.message)

    # ---------- lời gọi bridge ----------

    def start_video(self, job_id: str, options: dict[str, Any], callback: BridgeCallback) -> None:
        self.call(f"b.startVideo({json.dumps(job_id)}, {json.dumps(options, ensure_ascii=False)})", callback)

    def list_jobs(self, callback: BridgeCallback) -> None:
        self.call("b.listJobs()", callback)

    def read_chunk(self, job_id: str, offset: int, length: int, callback: BridgeCallback) -> None:
        self.call(f"b.readChunk({json.dumps(job_id)}, {int(offset)}, {int(length)})", callback)

    def release(self, job_id: str, callback: BridgeCallback) -> None:
        self.call(f"b.release({json.dumps(job_id)})", callback)

    def call(self, expr: str, callback: BridgeCallback) -> None:
        """callback(result, error): result là object bridge trả về, error khác rỗng nếu không gọi được."""
        frame = self._frame
        if self.state != BRIDGE_READY or frame is None or not frame.isValid():
            callback(None, "YTS Bridge chưa sẵn sàng")
            return

        def on_raw(raw: Any) -> None:
            if raw is None:
                callback(None, "YTS Bridge không phản hồi")
                return
            data = _loads(raw)
            if "__error" in data:
                callback(None, f"Lỗi gọi bridge: {data['__error']}")
                return
            result = data.get("result")
            callback(result if isinstance(result, dict) else None, "" if isinstance(result, dict) else "Bridge trả kết quả lạ")

        self._run(frame, _wrap_call(expr), on_raw, timeout_ms=CALL_TIMEOUT_MS)

    def _run(self, frame: QWebEngineFrame, script: str, callback: Callable[[Any], None], timeout_ms: int) -> None:
        done = {"v": False}

        def finish(result: Any) -> None:
            if done["v"]:
                return
            done["v"] = True
            callback(result)

        QTimer.singleShot(timeout_ms, lambda: finish(None))
        try:
            frame.runJavaScript(script, 0, finish)
        except RuntimeError:
            finish(None)

    # ---------- nội bộ ----------

    def _set_state(self, state: str, message: str) -> None:
        self.state = state
        self.message = message
        self.state_changed.emit(state, message)

    def _resolve_waiters(self, ok: bool, message: str) -> None:
        waiters, self._ready_waiters = self._ready_waiters, []
        for waiter in waiters:
            waiter(ok, message)


def _loads(raw: Any) -> dict[str, Any]:
    try:
        data = json.loads(raw) if isinstance(raw, str) else {}
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}
