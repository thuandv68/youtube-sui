"""Điều khiển chat muse.ai qua DOM trên một trang riêng dùng chung profile đăng nhập Muse.

Muse chỉ hydrate khi trang đang hiển thị (document.visibilityState = visible; trang không gắn view
hoặc view bị ẩn thì ô chat không bao giờ hoạt động — kiểm chứng 2026-09-30). Vì vậy trang điều khiển
nằm trong một cửa sổ Tool không viền, luôn "hiển thị" nhưng đặt ngoài màn hình, không lên taskbar.

Muse không có SDK: gõ tin → bấm Gửi → chờ thẻ video xuất hiện trong câu trả lời
→ đọc blob của video. Client chỉ biết DOM; hàng đợi/CSV nằm ở MuseRunner.
"""

from __future__ import annotations

import base64
import binascii
import json
import mimetypes
import time
import uuid
from pathlib import Path
from typing import Any, Callable

from PySide6.QtCore import QEvent, QObject, QPoint, QPointF, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QKeyEvent, QMouseEvent
from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import QApplication, QWidget

from providers.muse import dom_scripts

MUSE_HOME_URL = "https://muse.ai/"
# Đoạn chat phụ mới: chưa tạo thread cho tới khi gửi tin đầu tiên, sau đó URL thành /thread/<uuid>.
MUSE_NEW_CHAT_URL = "https://muse.ai/thread/new"

MUSE_IDLE = "idle"
MUSE_LOADING = "loading"
MUSE_READY = "ready"
MUSE_NOT_LOGGED_IN = "not_logged_in"
MUSE_ERROR = "error"

READY_TIMEOUT_SEC = 60
READY_INTERVAL_MS = 1500
CALL_TIMEOUT_MS = 20000
FILL_TO_SUBMIT_MS = 500
SEND_CONFIRM_SEC = 25
SUBMIT_ATTEMPTS = 6
SUBMIT_RETRY_MS = 1500
ATTACH_TIMEOUT_SEC = 60
ATTACH_RETRY_MS = 500
ATTACH_FALLBACK_WAIT_MS = 3000
DOWNLOAD_TIMEOUT_SEC = 120
CHUNK_CHARS = 1024 * 1024
USAGE_TIMEOUT_SEC = 8
SINGLE_BAR_CONFIRM_MS = 1500
CLOSE_ATTEMPTS = 3

ResultCallback = Callable[[dict[str, Any] | None, str], None]


class _MusePage(QWebEnginePage):
    def __init__(self, profile: QWebEngineProfile, on_console: Callable[[str], None], parent: QObject) -> None:
        super().__init__(profile, parent)
        self._on_console = on_console

    def javaScriptConsoleMessage(self, level, message, line_number, source_id) -> None:  # noqa: N802
        if level == QWebEnginePage.JavaScriptConsoleMessageLevel.ErrorMessageLevel:
            self._on_console(f"lỗi console: {message} ({str(source_id)[:120]}:{line_number})")

    # Trang điều khiển nằm ngoài màn hình: hộp thoại JS (vd. "Rời trang?" khi còn tin chưa gửi xong)
    # không ai bấm được và chặn trang. Tự trả lời, chỉ ghi log.
    def javaScriptAlert(self, security_origin, message) -> None:  # noqa: N802
        self._on_console(f"hộp thoại alert: {message[:200]}")

    def javaScriptConfirm(self, security_origin, message) -> bool:  # noqa: N802
        self._on_console(f"hộp thoại confirm (tự đồng ý): {message[:200]}")
        return True


class MuseClient(QObject):
    """Các thao tác DOM trên chat Muse; mọi kết quả trả qua callback.

    Lớp con cho trang chat khác (Meta AI) đổi các thuộc tính lớp bên dưới và module script
    (cùng tên hàm: STATE_JS, fill_js, submit_js, count_js, poll_js, start_download_js, read_chunk_js, release_js).
    """

    NAME = "Muse"
    HOST = "muse.ai"
    HOME_URL = MUSE_HOME_URL
    NEW_CHAT_URL = MUSE_NEW_CHAT_URL
    # Đường dẫn trang chat mới; trang chưa tới đúng đường dẫn này thì chưa coi là sẵn sàng.
    NEW_CHAT_PATH = "/thread/new"
    # URL đoạn chat đã tạo chứa chuỗi này (để mở lại đúng đoạn chat khi trang bị tải lại).
    CHAT_PATH_MARK = "/thread/"
    scripts = dom_scripts

    state_changed = Signal(str, str)
    diag = Signal(str)

    def __init__(self, profile: QWebEngineProfile, host: QWidget | None = None) -> None:
        super().__init__(host)
        self.page = _MusePage(profile, self.diag.emit, self)
        # Cửa sổ con của `host` (đóng theo app), kích thước như màn hình laptop để Muse render bố cục desktop.
        self.view = QWebEngineView(host)
        self.view.setWindowFlags(
            Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self.view.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.view.setMouseTracking(True)
        # Không giữ app sống sau khi đóng cửa sổ chính.
        self.view.setAttribute(Qt.WidgetAttribute.WA_QuitOnClose, False)
        self._attach_page(self.page)
        self.view.resize(1280, 800)
        self.state = MUSE_IDLE
        self.message = ""
        self._ready_waiters: list[Callable[[bool, str], None]] = []
        self._ready_deadline = 0.0
        # Đoạn chat đang dùng (/thread/<uuid>); trang bị tải lại thì mở lại đúng đoạn chat này.
        self.chat_url = ""
        # Đang chờ trang đúng URL này (vd. /thread/new) mới coi là sẵn sàng, tránh đọc nhầm trang cũ.
        self._expect_path = ""
        # Đang chờ loadFinished của lần page.load gần nhất (xem _load_and_wait).
        self._load_pending = False
        self._ready_timer = QTimer(self)
        self._ready_timer.setSingleShot(True)
        self._ready_timer.timeout.connect(self._probe_ready)
        self._hovering_missing_video = False

    def _attach_page(self, page: QWebEnginePage) -> None:
        self.view.setPage(page)
        page.loadFinished.connect(lambda ok: self.diag.emit(f"tải trang xong ok={ok} url={page.url().toString()}"))
        page.renderProcessTerminated.connect(self._on_render_terminated)

    def set_profile(self, profile: QWebEngineProfile) -> None:
        """Đổi tài khoản Muse: trang điều khiển mới dùng profile của tài khoản đó, mở lại từ đầu."""
        if self.page.profile() is profile:
            return
        old = self.page
        self._ready_timer.stop()
        self.page = _MusePage(profile, self.diag.emit, self)
        self._attach_page(self.page)
        old.deleteLater()
        self.chat_url = ""
        self._expect_path = ""
        self._load_pending = False
        self._set_state(MUSE_IDLE, "")
        self._resolve(False, f"Đã đổi tài khoản {self.NAME}")

    # ---------- chạy script ----------

    def run(self, script: str, callback: ResultCallback, timeout_ms: int = CALL_TIMEOUT_MS) -> None:
        """Chạy script, callback(result, error) đúng một lần (kể cả khi trang không phản hồi)."""
        done = {"value": False}
        timer = QTimer(self)
        timer.setSingleShot(True)

        def finish(result: dict[str, Any] | None, error: str) -> None:
            if done["value"]:
                return
            done["value"] = True
            timer.stop()
            timer.deleteLater()
            callback(result, error)

        def on_result(raw: object) -> None:
            if not isinstance(raw, str):
                finish(None, f"Script {self.NAME} không trả kết quả (raw={type(raw).__name__})")
                return
            try:
                result = json.loads(raw)
            except json.JSONDecodeError:
                finish(None, f"Kết quả script {self.NAME} không phải JSON: {raw[:200]}")
                return
            if not isinstance(result, dict):
                finish(None, f"Kết quả script {self.NAME} sai định dạng")
                return
            finish(result, "")

        timer.timeout.connect(lambda: finish(None, f"Trang {self.NAME} không phản hồi"))
        timer.start(timeout_ms)
        self.page.runJavaScript(script, on_result)

    # ---------- sẵn sàng / đăng nhập ----------

    def _keep_visible(self) -> None:
        """Hiện cửa sổ điều khiển ngoài vùng desktop, không che giao diện chính."""
        # Widget vẫn visible với Chromium nhưng không phủ lên cửa sổ app chính.
        self.view.move(-10000, -10000)
        if not self.view.isVisible():
            self.view.show()

    def ensure_ready(self, callback: Callable[[bool, str], None]) -> None:
        """callback(ok, message) khi chat Muse đã đăng nhập và có ô nhập tin."""
        self._keep_visible()
        self._ready_waiters.append(callback)
        if self.state == MUSE_LOADING:
            return
        # Lần trước chưa đăng nhập: tải lại trang để nhận cookie vừa đăng nhập ở tab Đăng nhập Muse.
        reuse_page = self.HOST in self.page.url().host() and self.state not in (MUSE_NOT_LOGGED_IN, MUSE_ERROR)
        self._set_state(MUSE_LOADING, f"Đang mở {self.NAME}...")
        self._ready_deadline = time.time() + READY_TIMEOUT_SEC
        if reuse_page:
            self._probe_ready()
        else:
            self._expect_path = ""
            self._load_and_wait(QUrl(self.chat_url or self.HOME_URL))
            self._ready_timer.start(READY_INTERVAL_MS)

    def open_new_chat(self, callback: Callable[[bool, str], None]) -> None:
        """Mở đoạn chat phụ mới (context Muse nhẹ); callback(ok, message) khi ô nhập sẵn sàng."""
        self._keep_visible()
        self._ready_waiters.append(callback)
        self._ready_timer.stop()
        self.chat_url = ""
        self._expect_path = self.NEW_CHAT_PATH
        self._set_state(MUSE_LOADING, "Đang mở đoạn chat mới...")
        self._ready_deadline = time.time() + READY_TIMEOUT_SEC
        self._load_and_wait(QUrl(self.NEW_CHAT_URL))
        self._ready_timer.start(READY_INTERVAL_MS)

    def open_chat(self, url: str, callback: Callable[[bool, str], None]) -> None:
        """Mở lại một đoạn chat đã có (vd. batch gửi trước khi app crash); callback(ok, message) khi trang sẵn sàng."""
        self._keep_visible()
        self._ready_waiters.append(callback)
        self._ready_timer.stop()
        self.chat_url = url
        self._expect_path = QUrl(url).path()
        self._set_state(MUSE_LOADING, "Đang mở lại đoạn chat cũ...")
        self._ready_deadline = time.time() + READY_TIMEOUT_SEC
        self._load_and_wait(QUrl(url))
        self._ready_timer.start(READY_INTERVAL_MS)

    def _load_and_wait(self, url: QUrl) -> None:
        """Tải URL; trang chỉ được coi là sẵn sàng sau loadFinished của CHÍNH lần tải này.

        Trang cũ đã ở /thread/new (app vừa mở) thì lần dò đầu khớp URL + thấy ô nhập của trang CŨ,
        tin được gõ vào đó rồi bị lần tải mới xoá mất -> "Đã bấm Gửi nhưng không thấy tin" (1216_pri).
        """
        page = self.page
        self._load_pending = True

        def done(_ok: bool) -> None:
            try:
                page.loadFinished.disconnect(done)
            except (RuntimeError, TypeError):
                pass
            if page is self.page:
                self._load_pending = False

        page.loadFinished.connect(done)
        page.load(url)

    def remember_chat_url(self) -> None:
        """Ghi lại URL đoạn chat hiện tại sau khi Muse tạo thread (/thread/<uuid>)."""
        url = self.page.url().toString()
        if self.CHAT_PATH_MARK in url and not url.rstrip("/").endswith("/new") and url != self.chat_url:
            self.chat_url = url
            self.diag.emit(f"đoạn chat hiện tại: {url}")

    def reload_chat(self) -> bool:
        """Tải lại đúng đoạn chat đang dùng (trang live có lúc ngừng nhận cập nhật từ server).

        False khi chưa biết URL đoạn chat (chưa tạo thread) thì không làm gì.
        """
        if not self.chat_url:
            return False
        self.diag.emit(f"tải lại đoạn chat {self.chat_url}")
        self._keep_visible()
        self.page.load(QUrl(self.chat_url))
        return True

    def reload(self) -> None:
        """Mở lại trang chat (vd. sau khi người dùng vừa đăng nhập ở tab Đăng nhập Muse)."""
        self._set_state(MUSE_IDLE, "")
        self.page.load(QUrl(self.HOME_URL))

    # ---------- hạn mức ----------

    def read_usage(self, callback: Callable[[list[dict[str, Any]] | None, str], None]) -> None:
        """Đọc Cài đặt > Mức sử dụng; callback(rows, lỗi). Không tốn hạn mức (không gửi tin nào)."""

        def on_ready(ok: bool, message: str) -> None:
            if not ok:
                callback(None, message)
                return
            self._press_key(Qt.Key.Key_Comma, Qt.KeyboardModifier.ControlModifier, ",")
            poll(time.time() + USAGE_TIMEOUT_SEC, attempt=1)

        def poll(deadline: float, attempt: int, single_seen: bool = False) -> None:
            def on_usage(result: dict[str, Any] | None, error: str) -> None:
                rows = ((result or {}).get("data") or {}).get("rows")
                if not error and (result or {}).get("ok") and isinstance(rows, list):
                    # Chỉ 1 thanh: tài khoản không có tokens, hoặc thanh thứ hai chưa kịp hiện; xem lại một lần.
                    if len(rows) == 1 and not single_seen:
                        QTimer.singleShot(SINGLE_BAR_CONFIRM_MS, lambda: poll(deadline + 2, attempt, True))
                        return
                    close(rows, CLOSE_ATTEMPTS)
                    return
                if time.time() > deadline:
                    # Phím đầu có thể rơi vào lúc trang còn bận: bấm lại một lần trước khi bỏ cuộc,
                    # chỉ khi hộp thoại chưa mở (bấm lúc đang mở sẽ đóng nó lại).
                    if attempt < 2 and (result or {}).get("code") == "no_dialog":
                        self._press_key(Qt.Key.Key_Comma, Qt.KeyboardModifier.ControlModifier, ",")
                        poll(time.time() + USAGE_TIMEOUT_SEC, attempt + 1)
                        return
                    self.diag.emit(f"không đọc được hạn mức: error={error!r} result={result}")
                    callback(None, "Không mở được Cài đặt Muse để đọc hạn mức")
                    return
                QTimer.singleShot(500, lambda: poll(deadline, attempt))

            self.run(dom_scripts.USAGE_JS, on_usage)

        def close(rows: list[dict[str, Any]], attempts_left: int) -> None:
            self._press_key(Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier, "")

            def on_check(result: dict[str, Any] | None, error: str) -> None:
                still_open = bool(((result or {}).get("data") or {}).get("open"))
                if still_open and attempts_left > 1:
                    close(rows, attempts_left - 1)
                    return
                if still_open:
                    self.diag.emit("hộp thoại Cài đặt Muse chưa đóng, tải lại trang chat")
                    self.page.load(QUrl(self.chat_url or MUSE_HOME_URL))
                    self._set_state(MUSE_IDLE, "")
                callback(rows, "")

            QTimer.singleShot(400, lambda: self.run(dom_scripts.USAGE_DIALOG_OPEN_JS, on_check))

        self.ensure_ready(on_ready)

    def _press_key(self, key: Qt.Key, modifiers: Qt.KeyboardModifier, text: str) -> None:
        """Phím thật qua Qt (trang nhận như người dùng bấm); sự kiện JS giả không mở được Cài đặt Muse."""
        target = self.view.focusProxy() or self.view
        for kind in (QEvent.Type.KeyPress, QEvent.Type.KeyRelease):
            QApplication.sendEvent(target, QKeyEvent(kind, key, modifiers, text))

    def _probe_ready(self) -> None:
        self.run(self.scripts.STATE_JS, self._on_state)

    def _on_state(self, result: dict[str, Any] | None, error: str) -> None:
        data = (result or {}).get("data") if isinstance((result or {}).get("data"), dict) else {}
        on_expected_page = self._on_expected_page(data)
        loading = getattr(self, "_load_pending", False) or self.page.isLoading()
        if data.get("logged_in") and on_expected_page and not loading:
            self._expect_path = ""
            self._set_state(MUSE_READY, f"{self.NAME} sẵn sàng")
            self._resolve(True, f"{self.NAME} sẵn sàng")
            return
        if data.get("not_logged_in"):
            self.diag.emit(f"chưa đăng nhập {self.NAME}: {data}")
            self._set_state(MUSE_NOT_LOGGED_IN, f"Chưa đăng nhập {self.NAME}")
            self._resolve(False, f"Chưa đăng nhập {self.NAME}. Mở tab Đăng nhập {self.NAME} để đăng nhập, không gửi video nào.")
            return
        if time.time() > self._ready_deadline:
            self.diag.emit(f"hết giờ chờ {self.NAME}: error={error!r} state={data}")
            self._set_state(MUSE_ERROR, f"Không mở được {self.NAME}")
            self._resolve(False, f"Không mở được chat {self.NAME} sau {READY_TIMEOUT_SEC}s ({error or data.get('url') or 'không rõ'})")
            return
        self._ready_timer.start(READY_INTERVAL_MS)

    def _on_expected_page(self, data: dict[str, Any]) -> bool:
        return not self._expect_path or self._expect_path in str(data.get("url") or "")

    def _resolve(self, ok: bool, message: str) -> None:
        waiters, self._ready_waiters = self._ready_waiters, []
        for waiter in waiters:
            waiter(ok, message)

    def _set_state(self, state: str, message: str) -> None:
        if (state, message) == (self.state, self.message):
            return
        self.state = state
        self.message = message
        self.state_changed.emit(state, message)

    def _on_render_terminated(self, status, code) -> None:
        self.diag.emit(f"render process bị dừng status={status} code={code}")
        self._set_state(MUSE_ERROR, f"Trang {self.NAME} bị crash")

    # ---------- gửi tin ----------

    def send_message(self, message: str, key: str, callback: Callable[[bool, str], None]) -> None:
        """Gõ + gửi tin; ok khi trong chat xuất hiện thêm một tin người dùng khớp `key`."""

        def fail(text: str) -> None:
            self.diag.emit(f"gửi tin lỗi: {text}")
            callback(False, text)

        def on_count(result: dict[str, Any] | None, error: str) -> None:
            if error or not (result or {}).get("ok"):
                fail(error or str((result or {}).get("message")))
                return
            before = int(((result or {}).get("data") or {}).get("count") or 0)
            self.run(self.scripts.fill_js(message), lambda r, e: on_filled(before, r, e))

        def on_filled(before: int, result: dict[str, Any] | None, error: str, attempt: int = 1) -> None:
            if error or not (result or {}).get("ok"):
                fail(error or str((result or {}).get("message")))
                return
            QTimer.singleShot(
                FILL_TO_SUBMIT_MS,
                lambda: self.run(self.scripts.submit_js(message), lambda r, e: on_submitted(before, r, e, attempt)),
            )

        def on_submitted(before: int, result: dict[str, Any] | None, error: str, attempt: int) -> None:
            code = str((result or {}).get("code") or "")
            if not error and (result or {}).get("ok"):
                confirm(before, time.time() + SEND_CONFIRM_SEC)
                return
            # Nút Gửi chỉ hiện khi React đã nhận chữ; Muse đang bận/trễ thì gõ lại rồi thử tiếp.
            if code in ("no_send_button", "send_disabled", "value_changed") and attempt < SUBMIT_ATTEMPTS:
                self.diag.emit(f"chưa gửi được ({code}), thử lại lần {attempt + 1}")
                QTimer.singleShot(
                    SUBMIT_RETRY_MS,
                    lambda: self.run(self.scripts.fill_js(message), lambda r, e: on_filled(before, r, e, attempt + 1)),
                )
                return
            fail(error or str((result or {}).get("message")))

        def confirm(before: int, deadline: float) -> None:
            def on_confirm(result: dict[str, Any] | None, error: str) -> None:
                count = int((((result or {}).get("data") or {}).get("count")) or 0)
                if count > before:
                    self.remember_chat_url()
                    callback(True, "")
                    return
                if time.time() > deadline:
                    fail(f"Đã bấm Gửi nhưng không thấy tin trong chat {self.NAME} sau {SEND_CONFIRM_SEC}s ({error or 'count=' + str(count)})")
                    return
                QTimer.singleShot(1000, lambda: confirm(before, deadline))

            self.run(self.scripts.count_js(key), on_confirm)

        self.run(self.scripts.count_js(key), on_count)

    def send_message_with_attachments(
        self,
        message: str,
        key: str,
        paths: list[str],
        callback: Callable[[bool, str], None],
    ) -> None:
        """Đính kèm ảnh vào composer Muse rồi gửi tin."""
        self.attach_images(
            paths,
            lambda ok, error: self.send_message(message, key, callback) if ok else callback(False, error),
        )

    def attach_images(self, paths: list[str], callback: Callable[[bool, str], None]) -> None:
        """Nạp ảnh trực tiếp vào composer và chờ upload xong, không mở file picker."""
        files = [str(Path(path).resolve()) for path in paths]
        missing = [path for path in files if not Path(path).is_file()]
        if missing:
            callback(False, "Không tìm thấy ảnh ref: " + ", ".join(missing))
            return
        if not files:
            callback(True, "")
            return
        deadline = time.time() + ATTACH_TIMEOUT_SEC
        attached_at = {"value": 0.0}
        encoded = [
            {
                "name": Path(path).name,
                "mime": mimetypes.guess_type(path)[0] or "image/png",
                "data": base64.b64encode(Path(path).read_bytes()).decode("ascii"),
            }
            for path in files
        ]

        def fail(text: str) -> None:
            self.diag.emit(f"gắn ảnh lỗi: {text}")
            callback(False, text)

        def on_attached(result: dict[str, Any] | None, error: str) -> None:
            if error or not (result or {}).get("ok"):
                fail(error or str((result or {}).get("message") or "Muse không nhận ảnh ref"))
                return
            attached_at["value"] = time.time()
            QTimer.singleShot(ATTACH_RETRY_MS, wait_ready)

        def wait_ready() -> None:
            self.run(self.scripts.attachment_state_js(len(files)), on_attachment_state)

        def on_attachment_state(result: dict[str, Any] | None, error: str) -> None:
            data = (result or {}).get("data") if isinstance((result or {}).get("data"), dict) else {}
            if not error and (result or {}).get("ok") and data.get("ready"):
                self.diag.emit(f"ảnh ref đã sẵn sàng: {', '.join(Path(path).name for path in files)}")
                callback(True, "")
                return
            if time.time() > deadline:
                fail(error or "Muse tải ảnh ref quá lâu")
                return
            # Một số phiên bản Muse không gắn data attribute cho thumbnail. Composer đã nhận file
            # và DOM không báo đang upload thì chờ ngắn rồi gửi; nút Gửi vẫn tự khóa nếu upload chưa xong.
            fallback_elapsed = time.time() - attached_at["value"] >= ATTACH_FALLBACK_WAIT_MS / 1000
            if attached_at["value"] and fallback_elapsed and not data.get("busy"):
                self.diag.emit("không đọc được thumbnail ảnh ref; tiếp tục sau thời gian chờ an toàn")
                callback(True, "")
                return
            QTimer.singleShot(ATTACH_RETRY_MS, wait_ready)

        self.run(
            self.scripts.attach_files_js(encoded),
            on_attached,
            timeout_ms=ATTACH_TIMEOUT_SEC * 1000,
        )

    def poll(self, key: str, callback: ResultCallback) -> None:
        self.remember_chat_url()
        def on_polled(result: dict[str, Any] | None, error: str) -> None:
            callback(result, error)
            if error or not (result or {}).get("ok") or self._hovering_missing_video:
                return
            videos = ((result or {}).get("data") or {}).get("videos") or []
            if not any(isinstance(video, dict) and not video.get("has_src") for video in videos):
                return
            hover_script = getattr(self.scripts, "hover_missing_video_js", None)
            if hover_script is None:
                return
            self._hovering_missing_video = True
            self.run(hover_script(key), self._on_missing_video_hovered)

        self.run(self.scripts.poll_js(key), on_polled)

    def _on_missing_video_hovered(self, result: dict[str, Any] | None, error: str) -> None:
        self._hovering_missing_video = False
        if error or not (result or {}).get("ok"):
            message = error or (result or {}).get("message") or "không rõ lỗi"
            self.diag.emit(f"không hover được ô video: {message}")
            return
        data = (result or {}).get("data") or {}
        snapshot = str(data.get("snapshot") or "")
        if snapshot:
            self.diag.emit(f"snapshot ô video: {snapshot}")
        if "x" not in data or "y" not in data:
            return
        # CSS :hover của Muse không được kích hoạt ổn định khi QWebEngineView nằm
        # ngoài desktop. Cho Chromium một vùng hiển thị thật trong lúc phát input,
        # nhưng để cửa sổ gần như trong suốt và trả nó ra ngoài ngay sau đó.
        screen = QApplication.primaryScreen()
        if screen is not None:
            self.view.setWindowOpacity(0.01)
            self.view.move(screen.availableGeometry().topLeft())
            self.view.show()
            self.view.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, False)
        self._send_mouse_move(float(data["x"]), float(data["y"]))
        # Video viewer của Muse lấy gateway token theo phiên workspace. Sau khi
        # reload/thread mới, token cũ có thể còn trong WebEngine; refresh session
        # trước khi click để Muse Set-Cookie được verwerkt trước khi player mount.
        self.page.runJavaScript(
            "fetch('/api/session', {credentials:'include', cache:'no-store'})"
            ".then(r => { window.__ytsMuseSessionStatus = r.status; return r.text(); })"
            ".catch(() => { window.__ytsMuseSessionStatus = -1; });"
        )
        QTimer.singleShot(
            900,
            lambda x=float(data["x"]), y=float(data["y"]): self._send_mouse_click(x, y),
        )
        # Không đưa view ra ngoài desktop ngay sau click: Muse hủy nguồn video khi
        # document bị rời trạng thái visible trong lúc HatchVideoPlayerProvider tải.
        # Lớp gần như trong suốt vẫn giữ app chính nhìn thấy.
        self.view.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.diag.emit(
            f"hover ô video {int(data.get('video') or 0) + 1} "
            f"({int(data.get('missing') or 0)} ô đang chờ dữ liệu)"
        )

    def _restore_hidden_view(self) -> None:
        """Đưa cửa sổ điều khiển về ngoài desktop sau khi Muse nhận hover."""
        self.view.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, False)
        self.view.setWindowOpacity(1.0)
        self.view.move(-10000, -10000)

    def _send_mouse_move(self, x: float, y: float) -> None:
        """Gửi input chuột vào Chromium mà không di chuyển con trỏ thật của người dùng."""
        width = max(2, self.view.width())
        height = max(2, self.view.height())
        x = max(1.0, min(float(width - 2), x))
        y = max(1.0, min(float(height - 2), y))
        # Đi qua một điểm lân cận trước để Chromium luôn nhận được chuyển động, kể cả nhiều
        # wrapper sau khi scroll đều có tâm ở cùng một tọa độ viewport.
        for local in (QPointF(max(1.0, x - 3.0), max(1.0, y - 3.0)), QPointF(x, y)):
            global_pos = QPointF(self.view.mapToGlobal(QPoint(round(local.x()), round(local.y()))))
            event = QMouseEvent(
                QEvent.Type.MouseMove,
                local,
                local,
                global_pos,
                Qt.MouseButton.NoButton,
                Qt.MouseButton.NoButton,
                Qt.KeyboardModifier.NoModifier,
            )
            QApplication.sendEvent(self.view, event)

    def _send_mouse_click(self, x: float, y: float) -> None:
        """Gửi click thật vào QWebEngineView để React nhận như thao tác người dùng."""
        width = max(2, self.view.width())
        height = max(2, self.view.height())
        point = QPointF(max(1.0, min(float(width - 2), x)), max(1.0, min(float(height - 2), y)))
        global_pos = QPointF(self.view.mapToGlobal(QPoint(round(point.x()), round(point.y()))))
        for event_type in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonRelease):
            event = QMouseEvent(
                event_type,
                point,
                point,
                global_pos,
                Qt.MouseButton.LeftButton,
                Qt.MouseButton.LeftButton if event_type == QEvent.Type.MouseButtonPress else Qt.MouseButton.NoButton,
                Qt.KeyboardModifier.NoModifier,
            )
            QApplication.sendEvent(self.view, event)

    # ---------- tải video ----------

    def download_video(
        self, key: str, index: int, callback: Callable[[bytes | None, str, dict[str, Any]], None], asset_id: str = ""
    ) -> None:
        """Đọc blob video thứ `index` trong câu trả lời; callback(bytes|None, lỗi, info)."""
        token = uuid.uuid4().hex
        deadline = time.time() + DOWNLOAD_TIMEOUT_SEC
        chunks: list[str] = []
        info: dict[str, Any] = {}

        def finish(payload: bytes | None, error: str) -> None:
            self.run(self.scripts.release_js(token), lambda *_: None)
            callback(payload, error, info)

        def on_started(result: dict[str, Any] | None, error: str) -> None:
            if error or not (result or {}).get("ok"):
                finish(None, error or str((result or {}).get("message")))
                return
            data = (result or {}).get("data") or {}
            # Poster-only card: viewer is open, wait for its video element to mount.
            if (result or {}).get("code") == "viewer_opened":
                if time.time() > deadline:
                    finish(None, "Muse mở media viewer quá lâu, không thấy nguồn video")
                    return
                QTimer.singleShot(700, lambda: self.run(
                    self.scripts.start_download_js(key, index, token), on_started
                ))
                return
            info.update(data)
            read(0)

        def read(offset: int) -> None:
            self.run(self.scripts.read_chunk_js(token, offset, CHUNK_CHARS), lambda r, e: on_chunk(offset, r, e))

        def on_chunk(offset: int, result: dict[str, Any] | None, error: str) -> None:
            if error or not (result or {}).get("ok"):
                finish(None, error or str((result or {}).get("message")))
                return
            data = (result or {}).get("data") or {}
            if data.get("state") != "done":
                if time.time() > deadline:
                    finish(None, f"Đọc video quá {DOWNLOAD_TIMEOUT_SEC}s")
                    return
                QTimer.singleShot(500, lambda: read(0))
                return
            chunk = str(data.get("chunk") or "")
            total = int(data.get("total") or 0)
            info.update(mime=data.get("mime"), size=data.get("size"), label=data.get("label") or info.get("label"))
            chunks.append(chunk)
            if chunk and offset + len(chunk) < total:
                read(offset + len(chunk))
                return
            b64 = "".join(chunks)
            if len(b64) != total:
                finish(None, f"Dữ liệu video thiếu ({len(b64)}/{total})")
                return
            try:
                finish(base64.b64decode(b64, validate=True), "")
            except (binascii.Error, ValueError) as exc:
                finish(None, f"Dữ liệu video lỗi: {exc}")

        self.run(self.scripts.start_download_js(key, index, token, asset_id), on_started)
