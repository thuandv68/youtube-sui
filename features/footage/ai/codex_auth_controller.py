"""Chạy `codex login/logout/login status` qua QProcess và phát trạng thái đăng nhập.

Tách khỏi `ui/pages/settings_page.py` để page chỉ còn lo hiển thị: controller
này không biết gì về widget, chỉ phát signal `state_changed(state, detail)`.
"""

from __future__ import annotations

from PySide6.QtCore import QObject, QProcess, QTimer, Signal

from features.footage.ai.codex_cli_client import build_codex_process


STATE_CHECKING = "checking"
STATE_LOGGED_IN = "logged_in"
STATE_NOT_LOGGED_IN = "not_logged_in"
STATE_LOGIN_RUNNING = "login_running"
STATE_LOGOUT_RUNNING = "logout_running"
STATE_RUNTIME_MISSING = "runtime_missing"
STATE_ERROR = "error"

STATUS_TIMEOUT_MS = 8000
LOGIN_TIMEOUT_MS = 90000
LOGOUT_TIMEOUT_MS = 15000


class CodexAuthController(QObject):
    """Quản lý vòng đời process Codex CLI cho việc kiểm tra/đăng nhập/đăng xuất."""

    state_changed = Signal(str, str)  # state, detail

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.state = ""
        self._status_process: QProcess | None = None
        self._status_timer: QTimer | None = None
        self._action_process: QProcess | None = None
        self._action_timer: QTimer | None = None
        self._action_kind = ""

    # --- API cho UI ---

    def refresh_login_status(self) -> None:
        """Kiểm tra trạng thái đăng nhập bằng `codex login status`."""
        self.cancel_status_check()
        process = build_codex_process(["login", "status"], parent=self)
        if process is None:
            self._emit_state(STATE_RUNTIME_MISSING)
            return

        self._emit_state(STATE_CHECKING)
        self._status_process = process
        process.finished.connect(self._handle_status_finished)
        process.errorOccurred.connect(self._handle_status_error)
        self._status_timer = self._start_timer(STATUS_TIMEOUT_MS, self._handle_status_timeout)
        process.start()

    def start_login(self) -> None:
        """Chạy `codex login` để mở trình duyệt đăng nhập ChatGPT."""
        process = build_codex_process(["login"], parent=self)
        if process is None:
            self._emit_state(STATE_RUNTIME_MISSING)
            return
        self._run_action(process, kind="login", timeout_ms=LOGIN_TIMEOUT_MS)

    def start_logout(self) -> None:
        """Chạy `codex logout`. UI phải tự xác nhận với user trước khi gọi hàm này."""
        process = build_codex_process(["logout"], parent=self)
        if process is None:
            self._emit_state(STATE_RUNTIME_MISSING)
            return
        self._run_action(process, kind="logout", timeout_ms=LOGOUT_TIMEOUT_MS)

    def cancel_status_check(self) -> None:
        self._status_timer = self._stop_timer(self._status_timer)
        if self._status_process is not None:
            self._status_process.kill()
            self._status_process.deleteLater()
            self._status_process = None

    # --- Xử lý `codex login status` ---

    def _handle_status_finished(self, exit_code: int = 0, exit_status: object = None) -> None:
        del exit_code, exit_status
        process = self._status_process
        if process is None or self.sender() is not process:
            return
        self._status_timer = self._stop_timer(self._status_timer)
        stdout = bytes(process.readAllStandardOutput()).decode("utf-8", errors="replace")
        stderr = bytes(process.readAllStandardError()).decode("utf-8", errors="replace")
        combined = f"{stdout}\n{stderr}".lower()
        process.deleteLater()
        self._status_process = None
        if "not logged in" in combined:
            self._emit_state(STATE_NOT_LOGGED_IN)
        elif "logged in" in combined:
            self._emit_state(STATE_LOGGED_IN)
        else:
            self._emit_state(STATE_ERROR, "Không xác định được trạng thái đăng nhập.")

    def _handle_status_error(self, _error: object) -> None:
        if self.sender() is not self._status_process:
            return
        self._emit_state(STATE_ERROR, "Không chạy được Codex CLI để kiểm tra trạng thái.")
        self.cancel_status_check()

    def _handle_status_timeout(self) -> None:
        if self._status_process is not None:
            self._status_process.kill()
        self._emit_state(STATE_ERROR, "Kiểm tra Codex CLI quá thời gian chờ (8 giây).")
        self.cancel_status_check()

    # --- Xử lý `codex login` / `codex logout` ---

    def _run_action(self, process: QProcess, kind: str, timeout_ms: int) -> None:
        self._emit_state(STATE_LOGIN_RUNNING if kind == "login" else STATE_LOGOUT_RUNNING)
        self._action_process = process
        self._action_kind = kind
        process.finished.connect(self._handle_action_finished)
        process.errorOccurred.connect(self._handle_action_error)
        self._action_timer = self._start_timer(timeout_ms, self._handle_action_timeout)
        process.start()

    def _handle_action_finished(self, exit_code: int = 0, exit_status: object = None) -> None:
        del exit_code, exit_status
        if self.sender() is not self._action_process:
            return
        self._clear_action()
        # Chạy lại status để lấy trạng thái thật sau khi login/logout xong.
        self.refresh_login_status()

    def _handle_action_error(self, _error: object) -> None:
        if self.sender() is not self._action_process:
            return
        self._finish_action_with_error("Không chạy được Codex CLI.")

    def _handle_action_timeout(self) -> None:
        if self._action_process is not None:
            self._action_process.kill()
        kind = self._action_kind or "thao tác"
        self._finish_action_with_error(f"Codex CLI {kind} quá thời gian chờ.")

    def _finish_action_with_error(self, message: str) -> None:
        self._clear_action()
        self._emit_state(STATE_ERROR, message)

    def _clear_action(self) -> None:
        self._action_timer = self._stop_timer(self._action_timer)
        if self._action_process is not None:
            self._action_process.deleteLater()
            self._action_process = None
        self._action_kind = ""

    # --- Helper ---

    def _emit_state(self, state: str, detail: str = "") -> None:
        self.state = state
        self.state_changed.emit(state, detail)

    def _start_timer(self, timeout_ms: int, slot) -> QTimer:
        timer = QTimer(self)
        timer.setSingleShot(True)
        timer.timeout.connect(slot)
        timer.start(timeout_ms)
        return timer

    @staticmethod
    def _stop_timer(timer: QTimer | None) -> None:
        if timer is not None:
            timer.stop()
            timer.deleteLater()
        return None
