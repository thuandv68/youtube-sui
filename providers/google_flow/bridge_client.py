"""Client gọi tool "YTS Bridge" chạy trong Google Flow.

Chỉ code chạy trong mini-app của Flow mới gọi được Flow SDK. App mở URL tool (mode=VIEW)
trên một QWebEnginePage ẩn dùng chung profile đăng nhập Google Flow, tìm frame có
`window.ytsBridge` rồi chạy JavaScript vào frame đó (QWebEngineFrame.runJavaScript).
Bridge trả kết quả đồng bộ dạng { ok, code, message, data }; việc tạo video chạy nền
trong tool nên app dùng mô hình start → poll → readChunk → release.

Ghép cặp phiên, kiểm tra schema kết quả và backoff kết nối lại nằm ở `bridge_protocol.py`.
"""

from __future__ import annotations

import json
import time
from typing import Any, Callable

from PySide6.QtCore import QObject, QTimer, QUrl, Signal
from PySide6.QtWebEngineCore import QWebEngineFrame, QWebEnginePage, QWebEngineProfile

from providers.google_flow.bridge_protocol import (
    SESSION_MISMATCH,
    Backoff,
    new_session_token,
    pair_script,
    parse_envelope,
    validate_result,
    wrap_call,
)

BRIDGE_IDLE = "idle"
BRIDGE_LOADING = "loading"
BRIDGE_READY = "ready"
BRIDGE_NOT_LOGGED_IN = "not_logged_in"
BRIDGE_ERROR = "error"
# Đang chờ mở lại tool sau lỗi tạm thời (backoff).
BRIDGE_RECONNECTING = "reconnecting"
# Vẫn gọi được nhưng nhiều lời gọi liên tiếp không phản hồi.
BRIDGE_UNRESPONSIVE = "unresponsive"

SUPPORTED_MAJOR_VERSION = "1"
REQUIRED_METHODS = ("ping", "startVideo", "getStatus", "listJobs", "readChunk", "release")
FIND_TIMEOUT_SEC = 60
FIND_INTERVAL_MS = 2000
CALL_TIMEOUT_MS = 15000
SLOW_CALL_MS = 3000
UNRESPONSIVE_STREAK = 3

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


def tool_url_problem(url: str) -> str:
    """Lý do URL không mở được bridge; rỗng nếu URL có dạng tool trong dự án."""
    text = (url or "").strip()
    if "/shared/tool/" in text:
        return (
            "Đây là link chia sẻ tool (shared/tool), tool không chạy trên trang này. Mở link đó bằng tài khoản Flow của app, "
            "bấm \"Dùng thử trong một dự án\", chọn dự án rồi copy link dạng flow.google.com/project/…/tool/…"
        )
    if "flow.google.com/project/" not in text or "/tool/" not in text:
        return "URL tool phải có dạng https://flow.google.com/project/<mã dự án>/tool/<mã tool>"
    return ""


class _BridgePage(QWebEnginePage):
    """Chuyển cảnh báo/lỗi console của trang tool (kể cả frame con) ra log chẩn đoán."""

    def __init__(self, profile: QWebEngineProfile, on_console: Callable[[str], None], parent: QObject) -> None:
        super().__init__(profile, parent)
        self._on_console = on_console

    def javaScriptConsoleMessage(self, level, message, line_number, source_id) -> None:  # noqa: N802
        if level == QWebEnginePage.JavaScriptConsoleMessageLevel.InfoMessageLevel:
            return
        name = "error" if level == QWebEnginePage.JavaScriptConsoleMessageLevel.ErrorMessageLevel else "warning"
        self._on_console(f"console {name}: {message} ({str(source_id)[:120]}:{line_number})")


class FlowBridgeClient(QObject):
    """Quản lý trang tool YTS Bridge và các lời gọi vào bridge."""

    state_changed = Signal(str, str)
    # Trang tool bị tải lại/crash khi đang sẵn sàng: mọi job đang chạy trong tool đã mất.
    page_reset = Signal(str)
    # Dòng chẩn đoán kỹ thuật cho file log VEO3 (không hiện trên giao diện).
    diag = Signal(str)

    def __init__(
        self,
        profile: QWebEngineProfile,
        parent: QObject | None = None,
        *,
        pairing: bool = True,
        auto_reconnect: bool = True,
    ) -> None:
        super().__init__(parent)
        self.page = _BridgePage(profile, self.diag.emit, self)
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
        self._load_started_at = 0.0
        self.pairing = pairing
        self.auto_reconnect = auto_reconnect
        self._session_token = ""
        self.backoff = Backoff()
        self._reconnect_timer = QTimer(self)
        self._reconnect_timer.setSingleShot(True)
        self._reconnect_timer.timeout.connect(self._reconnect_now)
        self._no_response_streak = 0

    def set_options(self, *, pairing: bool, auto_reconnect: bool) -> None:
        """Bật/tắt ghép cặp phiên và tự kết nối lại; ghép cặp áp dụng từ lần mở tool kế tiếp."""
        if (pairing, auto_reconnect) != (self.pairing, self.auto_reconnect):
            self.diag.emit(f"tùy chọn bridge: pairing={pairing} auto_reconnect={auto_reconnect}")
        self.pairing = pairing
        self.auto_reconnect = auto_reconnect
        if not auto_reconnect and self._reconnect_timer.isActive():
            self._reconnect_timer.stop()
            self._set_state(BRIDGE_ERROR, "Đã tắt tự kết nối lại YTS Bridge")
            self._resolve_waiters(False, self.message)

    @property
    def is_connected(self) -> bool:
        return self.state in (BRIDGE_READY, BRIDGE_UNRESPONSIVE) and self._frame is not None

    # ---------- vòng đời trang ----------

    def ensure_ready(self, tool_url: str, callback: Callable[[bool, str], None]) -> None:
        """Gọi callback(ok, message) khi bridge sẵn sàng; tự mở lại URL nếu cần."""
        if self.is_connected and tool_url == self.tool_url:
            callback(True, self.message)
            return
        problem = tool_url_problem(tool_url)
        if problem:
            self.tool_url = tool_url
            self.diag.emit(f"URL tool không hợp lệ: {tool_url}")
            self._set_state(BRIDGE_ERROR, problem)
            callback(False, problem)
            return
        self._ready_waiters.append(callback)
        if self.state in (BRIDGE_LOADING, BRIDGE_RECONNECTING) and tool_url == self.tool_url:
            return
        self._reconnect_timer.stop()
        self.load(tool_url)

    def reconnect(self, reason: str) -> None:
        """Bỏ phiên hiện tại (vd. tool không phản hồi quá lâu); lần ensure_ready sau sẽ mở lại tool."""
        self.diag.emit(f"reconnect: {reason}")
        was_connected = self.is_connected
        self._frame = None
        self._session_token = ""
        self._set_state(BRIDGE_ERROR, reason)
        if was_connected:
            self.page_reset.emit(reason)

    def clear_cache_and_reload(self, callback: Callable[[bool, str], None]) -> None:
        """Xóa HTTP cache của profile Flow (giữ cookie đăng nhập) rồi mở lại tool.

        Người dùng hay gỡ lỗi "bất thường" của Flow bằng cách xóa cache trình duyệt; không xóa
        cookie vì sẽ phải đăng nhập lại.
        """
        self.diag.emit("xóa HTTP cache của profile Google Flow (giữ cookie) rồi mở lại tool")
        self.page.profile().clearHttpCache()
        self._reconnect_timer.stop()
        self._frame = None
        self._probing = False
        self._set_state(BRIDGE_LOADING, "Đang xóa cache và mở lại tool YTS Bridge...")
        self._ready_waiters.append(callback)
        QTimer.singleShot(3000, lambda: self.load(self.tool_url))

    def load(self, tool_url: str) -> None:
        self.tool_url = tool_url
        self._frame = None
        self._session_token = ""
        self._no_response_streak = 0
        self._probing = False
        self._set_state(BRIDGE_LOADING, "Đang mở tool YTS Bridge...")
        self.diag.emit(f"load {tool_url}")
        self._load_started_at = time.monotonic()
        self.page.load(QUrl(tool_url))

    def _on_load_started(self) -> None:
        if self.is_connected:
            self._frame = None
            self._set_state(BRIDGE_LOADING, "Trang tool đang tải lại...")
            self.page_reset.emit("Trang tool YTS Bridge bị tải lại")

    def _on_render_terminated(self, status, code: int) -> None:
        self.diag.emit(f"renderProcessTerminated status={status} code={code}")
        was_ready = self.is_connected
        self._frame = None
        message = f"Trang tool bị dừng (mã {code})"
        self._set_state(BRIDGE_ERROR, message)
        if was_ready:
            # Runner có thể đã gọi ensure_ready (mở lại tool) ngay trong page_reset.
            self.page_reset.emit("Trang tool YTS Bridge bị dừng")
        if self.state == BRIDGE_ERROR:
            self._fail_transient(message)

    def _on_load_finished(self, ok: bool) -> None:
        if self.state != BRIDGE_LOADING:
            return
        url = self.page.url().toString()
        self.diag.emit(f"loadFinished ok={ok} sau {time.monotonic() - self._load_started_at:.1f}s url={url}")
        if "accounts.google.com" in url:
            self._set_state(BRIDGE_NOT_LOGGED_IN, "Chưa đăng nhập Google Flow")
            self._resolve_waiters(False, self.message)
            return
        if not ok:
            self._fail_transient("Không mở được trang tool YTS Bridge")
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
        self.diag.emit(f"dò bridge lần {round_id}: {len(frames)} frame")
        pending = {"n": len(frames), "found": False}

        def on_result(frame: QWebEngineFrame, raw: Any) -> None:
            if round_id != self._find_round:
                return
            pending["n"] -= 1
            info = parse_envelope(raw)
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
            urls = [f.url().toString()[:100] for f in self._all_frames() if f.isValid()]
            self.diag.emit(f"hết {FIND_TIMEOUT_SEC}s không thấy bridge; frame hiện có: {urls}")
            self._fail_transient("Không tìm thấy YTS Bridge trong trang tool (kiểm tra URL tool)")
            return
        QTimer.singleShot(FIND_INTERVAL_MS, self._probe_frames)

    def _on_bridge_found(self, frame: QWebEngineFrame, info: dict[str, Any]) -> None:
        self._probing = False
        version = str(info.get("version") or "")
        keys = set(info.get("keys") or [])
        self.diag.emit(
            f"thấy bridge sau {time.monotonic() - self._load_started_at:.1f}s ở frame {frame.url().toString()[:100]} "
            f"version={version} keys={sorted(keys)}"
        )
        missing = [name for name in REQUIRED_METHODS if name not in keys]
        if version.split(".")[0] != SUPPORTED_MAJOR_VERSION or missing:
            detail = f"version {version or '?'}" + (f", thiếu {', '.join(missing)}" if missing else "")
            self._set_state(BRIDGE_ERROR, f"YTS Bridge không tương thích ({detail})")
            self._resolve_waiters(False, self.message)
            return
        if not self.pairing:
            self._mark_ready(frame, version, paired=False)
            return
        token = new_session_token()

        def on_paired(raw: Any) -> None:
            if self.state != BRIDGE_LOADING:
                return
            info = parse_envelope(raw)
            self.diag.emit(f"ghép cặp phiên: {info or 'không phản hồi'}")
            if not info.get("paired"):
                reason = info.get("error") or ("frame đã thuộc phiên khác" if info else "không phản hồi")
                self._fail_transient(f"Không ghép cặp được với YTS Bridge ({reason})")
                return
            self._session_token = token
            self._mark_ready(frame, version, paired=True)

        self._run(frame, pair_script(token), on_paired, timeout_ms=5000)

    def _mark_ready(self, frame: QWebEngineFrame, version: str, *, paired: bool) -> None:
        self._frame = frame
        self.version = version
        self._no_response_streak = 0
        self.backoff.reset()
        suffix = " · đã ghép cặp phiên" if paired else ""
        self._set_state(BRIDGE_READY, f"YTS Bridge v{version} sẵn sàng{suffix}")
        self._resolve_waiters(True, self.message)

    def _fail_transient(self, message: str) -> None:
        """Lỗi có thể hết khi mở lại tool: thử lại theo backoff nếu có người đang chờ bridge."""
        self._frame = None
        self._probing = False
        if not self.auto_reconnect or not self._ready_waiters:
            self._set_state(BRIDGE_ERROR, message)
            self._resolve_waiters(False, message)
            return
        delay = self.backoff.next_delay()
        if delay is None:
            final = f"{message} (đã thử kết nối lại {self.backoff.max_attempts} lần)"
            self.backoff.reset()
            self._set_state(BRIDGE_ERROR, final)
            self._resolve_waiters(False, final)
            return
        self._set_state(
            BRIDGE_RECONNECTING,
            f"{message}. Thử lại sau {delay:g}s (lần {self.backoff.attempts}/{self.backoff.max_attempts})",
        )
        self._reconnect_timer.start(int(delay * 1000))

    def _reconnect_now(self) -> None:
        if self.state == BRIDGE_RECONNECTING:
            self.load(self.tool_url)

    # ---------- lời gọi bridge ----------

    def start_video(self, job_id: str, options: dict[str, Any], callback: BridgeCallback) -> None:
        self.call(f"b.startVideo({json.dumps(job_id)}, {json.dumps(options, ensure_ascii=False)})", callback)

    def list_jobs(self, callback: BridgeCallback) -> None:
        self.call("b.listJobs()", callback)

    def read_chunk(self, job_id: str, offset: int, length: int, callback: BridgeCallback) -> None:
        self.call(
            f"b.readChunk({json.dumps(job_id)}, {int(offset)}, {int(length)})", callback,
            request={"offset": int(offset), "length": int(length)},
        )

    def release(self, job_id: str, callback: BridgeCallback) -> None:
        self.call(f"b.release({json.dumps(job_id)})", callback)

    def call(self, expr: str, callback: BridgeCallback, request: dict[str, Any] | None = None) -> None:
        """callback(result, error): result là object bridge trả về đã kiểm schema, error khác rỗng nếu lỗi."""
        frame = self._frame
        name = expr.split("(", 1)[0]
        method = name.removeprefix("b.")
        if not self.is_connected or frame is None or not frame.isValid():
            self.diag.emit(f"{name}: bridge chưa sẵn sàng (state={self.state}, frame={'ok' if frame is not None else 'none'})")
            callback(None, "YTS Bridge chưa sẵn sàng")
            return
        started = time.monotonic()

        def on_raw(raw: Any) -> None:
            elapsed_ms = int((time.monotonic() - started) * 1000)
            if raw is None:
                self.diag.emit(f"{name}: không phản hồi sau {elapsed_ms}ms (timeout {CALL_TIMEOUT_MS}ms)")
                self._note_no_response()
                callback(None, "YTS Bridge không phản hồi")
                return
            self._note_response()
            if elapsed_ms >= SLOW_CALL_MS:
                self.diag.emit(f"{name}: chậm {elapsed_ms}ms")
            data = parse_envelope(raw)
            if data.get("__error") == SESSION_MISMATCH:
                self._on_session_lost(name)
                callback(None, "Mất phiên ghép cặp với YTS Bridge (tool đã tải lại)")
                return
            if "__error" in data:
                self.diag.emit(f"{name}: lỗi JS {data['__error']}")
                callback(None, f"Lỗi gọi bridge: {data['__error']}")
                return
            result, problem = validate_result(method, data.get("result"), request)
            if problem:
                self.diag.emit(f"{name}: thông điệp sai định dạng, bỏ qua: {problem}")
                callback(None, f"Bridge trả kết quả sai định dạng ({problem})")
                return
            if result and result.get("dropped"):
                self.diag.emit(f"{name}: bỏ {result['dropped']} phần tử sai định dạng")
            callback(result, "")

        self._run(frame, wrap_call(expr, self._session_token), on_raw, timeout_ms=CALL_TIMEOUT_MS)

    def _note_no_response(self) -> None:
        self._no_response_streak += 1
        if self._no_response_streak >= UNRESPONSIVE_STREAK and self.state == BRIDGE_READY:
            self._set_state(BRIDGE_UNRESPONSIVE, f"YTS Bridge không phản hồi ({self._no_response_streak} lần liên tiếp)")

    def _note_response(self) -> None:
        self._no_response_streak = 0
        if self.state == BRIDGE_UNRESPONSIVE:
            self._set_state(BRIDGE_READY, f"YTS Bridge v{self.version} phản hồi trở lại")

    def _on_session_lost(self, name: str) -> None:
        if self._frame is None:
            return
        self.diag.emit(f"{name}: mã phiên trong frame không khớp → tool đã tải lại hoặc bị thay thế")
        self._frame = None
        self._session_token = ""
        self._set_state(BRIDGE_ERROR, "Mất phiên ghép cặp với YTS Bridge")
        self.page_reset.emit("Tool YTS Bridge đã tải lại (mất phiên ghép cặp)")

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
        if (state, message) != (self.state, self.message):
            self.diag.emit(f"state {self.state} → {state}: {message}")
        self.state = state
        self.message = message
        self.state_changed.emit(state, message)

    def _resolve_waiters(self, ok: bool, message: str) -> None:
        waiters, self._ready_waiters = self._ready_waiters, []
        for waiter in waiters:
            waiter(ok, message)

