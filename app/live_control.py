"""Giám sát và điều khiển app đang chạy từ bên ngoài (Claude Code, script), kể cả khi người dùng tự mở app.

Ba thứ, đều trong data/live/:
- live_<thời gian>.log: mọi dòng Nhật ký + cảnh báo của phiên app này (luôn bật, không cần bấm chạy gì).
- status.json: ảnh chụp trạng thái, ghi lại mỗi STATUS_INTERVAL_MS (luồng nào chạy, job, tài khoản, lỗi gần nhất).
- control.json: cổng + token của HTTP server điều khiển (chỉ nghe 127.0.0.1, mọi request phải có header X-Token).

Dùng nhanh: python dev_scripts/ctl.py status | log 100 | stop | start | retry | shot ...
"""

from __future__ import annotations

import json
import os
import secrets
import threading
import time
from collections import Counter, deque
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable
from urllib.parse import parse_qs, urlparse

from PySide6.QtCore import QObject, QTimer, Signal, Slot

from app.atomic_io import write_text_atomic
from app.constants import APP_VERSION
from app.paths import user_data_dir

STATUS_INTERVAL_MS = 5000
MAX_LIVE_LOGS = 20
MEMORY_LINES = 1000
PORT_FIRST = 47821
PORT_TRIES = 20
CALL_TIMEOUT_SEC = 20.0


def live_dir() -> Path:
    path = user_data_dir() / "live"
    path.mkdir(parents=True, exist_ok=True)
    return path


# ---------- log phiên ----------


class LiveLog:
    """Ghi mọi dòng Nhật ký ra file của phiên app này, giữ thêm vài trăm dòng cuối trong RAM cho /log."""

    def __init__(self) -> None:
        folder = live_dir()
        logs = sorted(folder.glob("live_*.log"), key=lambda p: p.stat().st_mtime, reverse=True)
        for old in logs[max(0, MAX_LIVE_LOGS - 1):]:
            old.unlink(missing_ok=True)
        self.path = folder / f"live_{datetime.now():%Y%m%d_%H%M%S}_{os.getpid()}.log"
        self.lines: deque[str] = deque(maxlen=MEMORY_LINES)
        self.problems: deque[str] = deque(maxlen=30)
        self._lock = threading.Lock()

    def write(self, level: str, message: str) -> None:
        line = f"{datetime.now():%Y-%m-%d %H:%M:%S} {level:<7} {message}"
        with self._lock:
            self.lines.append(line)
            if level in ("WARN", "ERROR", "ALERT"):
                self.problems.append(line)
            try:
                with self.path.open("a", encoding="utf-8") as handle:
                    handle.write(line + "\n")
            except OSError:
                pass

    def tail(self, count: int) -> list[str]:
        with self._lock:
            return list(self.lines)[-max(1, count):]


# ---------- chạy lệnh trên luồng GUI ----------


class _GuiCall:
    def __init__(self, fn: Callable[[], Any]) -> None:
        self.fn = fn
        self.done = threading.Event()
        self.result: Any = None
        self.error = ""


class _GuiBridge(QObject):
    """Signal phát từ thread HTTP, slot chạy trên luồng GUI (QueuedConnection tự động)."""

    call = Signal(object)

    def __init__(self, parent: QObject) -> None:
        super().__init__(parent)
        self.call.connect(self._run)

    @Slot(object)
    def _run(self, item: _GuiCall) -> None:
        try:
            item.result = item.fn()
        except Exception as exc:  # noqa: BLE001 - trả lỗi về cho người gọi
            item.error = f"{type(exc).__name__}: {exc}"
        finally:
            item.done.set()

    def run(self, fn: Callable[[], Any], timeout: float = CALL_TIMEOUT_SEC) -> tuple[Any, str]:
        item = _GuiCall(fn)
        self.call.emit(item)
        if not item.done.wait(timeout):
            return None, f"luồng GUI không phản hồi sau {timeout:.0f}s (app đang treo?)"
        return item.result, item.error


# ---------- HTTP server ----------


class _Handler(BaseHTTPRequestHandler):
    server_version = "YoutubeSuiteLive/1"
    control: "LiveControl"

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002 - không in ra stderr
        return

    def _send(self, code: int, payload: Any) -> None:
        body = json.dumps(payload, ensure_ascii=False, indent=1, default=str).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _authorized(self) -> bool:
        token = self.headers.get("X-Token", "")
        if token and secrets.compare_digest(token, self.control.token):
            return True
        self._send(401, {"ok": False, "error": "thiếu hoặc sai X-Token (xem data/live/control.json)"})
        return False

    def do_GET(self) -> None:  # noqa: N802
        if not self._authorized():
            return
        url = urlparse(self.path)
        self._dispatch("GET", url.path, {k: v[-1] for k, v in parse_qs(url.query).items()})

    def do_POST(self) -> None:  # noqa: N802
        if not self._authorized():
            return
        url = urlparse(self.path)
        length = int(self.headers.get("Content-Length") or 0)
        try:
            body = json.loads(self.rfile.read(length) or b"{}") if length else {}
        except ValueError:
            self._send(400, {"ok": False, "error": "body không phải JSON"})
            return
        params = {k: v[-1] for k, v in parse_qs(url.query).items()}
        if isinstance(body, dict):
            params.update(body)
        self._dispatch("POST", url.path, params)

    def _dispatch(self, method: str, path: str, params: dict[str, Any]) -> None:
        route = self.control.routes.get((method, path.rstrip("/") or "/"))
        if route is None:
            self._send(404, {"ok": False, "error": f"không có {method} {path}", "routes": self.control.route_list()})
            return
        try:
            result = route(params)
        except Exception as exc:  # noqa: BLE001
            self._send(500, {"ok": False, "error": f"{type(exc).__name__}: {exc}"})
            return
        self._send(200, result)


# ---------- điều khiển ----------


class LiveControl(QObject):
    """Gắn vào MainWindow: log phiên, status.json định kỳ, HTTP điều khiển trên 127.0.0.1."""

    def __init__(self, window: Any) -> None:
        super().__init__(window)
        self.window = window
        self.log = LiveLog()
        self.started_at = time.time()
        self.token = secrets.token_urlsafe(24)
        self.port = 0
        self._bridge = _GuiBridge(self)
        self._server: ThreadingHTTPServer | None = None
        self.routes: dict[tuple[str, str], Callable[[dict[str, Any]], Any]] = {
            ("GET", "/"): lambda p: {"ok": True, "routes": self.route_list()},
            ("GET", "/status"): lambda p: self._gui(self.snapshot),
            ("GET", "/log"): lambda p: {"ok": True, "lines": self.log.tail(int(p.get("n", 100)))},
            ("GET", "/screenshot"): lambda p: self._gui(self._screenshot),
            ("POST", "/show"): lambda p: self._gui(lambda: self._show(str(p.get("page", "")))),
            ("POST", "/muse/start"): lambda p: self._gui(lambda: self._muse_start(str(p.get("csv", "")))),
            ("POST", "/muse/stop"): lambda p: self._gui(self._muse_stop),
            ("POST", "/muse/retry-errors"): lambda p: self._gui(self._muse_retry_errors),
            ("POST", "/muse/mode"): lambda p: self._gui(lambda: self._muse_mode(str(p.get("mode", "")))),
            ("POST", "/muse/batch-size"): lambda p: self._gui(lambda: self._muse_batch(int(p.get("size", 0)))),
            ("POST", "/muse/switch-account"): lambda p: self._gui(
                lambda: self._muse_switch(int(p.get("lane", 1)), str(p.get("account", "")))
            ),
            ("POST", "/muse/check-accounts"): lambda p: self._gui(self._muse_check_accounts),
            ("POST", "/eval"): lambda p: self._gui(lambda: self._eval(str(p.get("code", "")))),
        }
        self._timer = QTimer(self)
        self._timer.setInterval(STATUS_INTERVAL_MS)
        self._timer.timeout.connect(self.write_status)

    def route_list(self) -> list[str]:
        return [f"{m} {p}" for m, p in self.routes]

    # ---------- vòng đời ----------

    def start(self) -> None:
        self.log.write("INFO", f"Phiên app pid={os.getpid()} v{APP_VERSION}; log phiên: {self.log.path}")
        self._start_server()
        self._timer.start()
        QTimer.singleShot(1000, self.write_status)

    def stop(self) -> None:
        self._timer.stop()
        try:
            self.write_status(closing=True)
        except Exception:  # noqa: BLE001
            pass
        if self._server is not None:
            threading.Thread(target=self._server.shutdown, daemon=True).start()
            self._server = None
        info = live_dir() / "control.json"
        try:
            if json.loads(info.read_text(encoding="utf-8")).get("pid") == os.getpid():
                info.unlink()
        except (OSError, ValueError):
            pass

    def _start_server(self) -> None:
        handler = type("LiveHandler", (_Handler,), {"control": self})
        for port in range(PORT_FIRST, PORT_FIRST + PORT_TRIES):
            try:
                server = ThreadingHTTPServer(("127.0.0.1", port), handler)
            except OSError:
                continue
            server.daemon_threads = True
            self._server = server
            self.port = port
            threading.Thread(target=server.serve_forever, name="LiveControlHTTP", daemon=True).start()
            break
        info = {
            "pid": os.getpid(), "port": self.port, "token": self.token,
            "url": f"http://127.0.0.1:{self.port}" if self.port else "",
            "started": datetime.fromtimestamp(self.started_at).isoformat(timespec="seconds"),
            "live_log": str(self.log.path), "status_file": str(live_dir() / "status.json"),
        }
        write_text_atomic(live_dir() / "control.json", json.dumps(info, ensure_ascii=False, indent=1))
        if self.port:
            self.log.write("INFO", f"Điều khiển từ xa: {info['url']} (chỉ máy này)")
        else:
            self.log.write("WARN", "Không mở được cổng điều khiển; chỉ có log + status.json")

    def _gui(self, fn: Callable[[], Any]) -> Any:
        result, error = self._bridge.run(fn)
        if error:
            return {"ok": False, "error": error}
        return result

    # ---------- trạng thái ----------

    def write_status(self, closing: bool = False) -> None:
        try:
            data = self.snapshot()
        except Exception as exc:  # noqa: BLE001
            data = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
        data["closing"] = closing
        try:
            write_text_atomic(live_dir() / "status.json", json.dumps(data, ensure_ascii=False, indent=1, default=str))
        except OSError:
            pass

    def snapshot(self) -> dict[str, Any]:
        w = self.window
        now = time.time()
        return {
            "ok": True,
            "time": datetime.now().isoformat(timespec="seconds"),
            "pid": os.getpid(),
            "version": APP_VERSION,
            "uptime_min": round((now - self.started_at) / 60, 1),
            "page": self._page_name(),
            "muse": self._muse_status(now),
            "veo3": {
                "running": w.video_runner.running,
                "active": w.video_runner.active_count(),
                "queued": w.video_runner.queued_count(),
            },
            "footage": {
                "csv": str(w.csv_path or ""),
                "search_running": w.runner.running,
                "download_running": w.downloader.running,
                "progress": w.progress_label.text() if w.progress_label.isVisible() else "",
                "percent": w.progress_percent_label.text(),
                "run_log": str(w.run_logger.log_path or ""),
            },
            "live_log": str(self.log.path),
            "recent_problems": list(self.log.problems)[-10:],
            "recent_log": self.log.tail(15),
        }

    def _page_name(self) -> str:
        w = self.window
        current = w.page_stack.currentWidget()
        named = {
            "veo3": w.video_page, "muse": w.muse_page, "muse_login": w.muse_login_page, "meta_login": w.meta_login_page,
        }
        for name, widget in named.items():
            if current is widget:
                return name
        return f"index_{w.page_stack.currentIndex()}"

    def _muse_status(self, now: float) -> dict[str, Any]:
        w = self.window
        page = w.muse_page
        jobs = list(getattr(page, "jobs", []) or [])
        cv = w.chat_video
        active_runners = cv.runners()
        lanes = []
        for _browser, _client, accounts, runner in w.muse_lanes:
            lanes.append(self._lane(runner, accounts, now, runner in active_runners))
        lanes.append(self._lane(w.meta_runner, w.meta_accounts, now, w.meta_runner in active_runners))
        errors = [{"id": j.asset_id, "row": j.row_number, "error": j.error} for j in jobs if j.status == "error"]
        return {
            "csv": str(getattr(page, "csv_path", "") or ""),
            "mode": cv.mode,
            "batch_size": cv.batch_size,
            "running": cv.running,
            "stopping": cv.stopping,
            "queued": len(w.chat_video_queue),
            "jobs": dict(Counter(j.status for j in jobs)),
            "total": len(jobs),
            "errors": errors[:20],
            "detail_log": str(w.muse_runner.logger.log_path or ""),
            "lanes": lanes,
        }

    @staticmethod
    def _lane(runner: Any, accounts: Any, now: float, in_mode: bool) -> dict[str, Any]:
        account = accounts.current() if accounts is not None else None
        acc: dict[str, Any] | None = None
        if account is not None:
            acc = {"id": account.id, "name": account.name}
            for key in ("free_percent", "tokens_percent", "videos_today", "cookie_invalid", "region_blocked", "quota_until"):
                if hasattr(account, key):
                    acc[key] = getattr(account, key)
            limit = getattr(account, "video_limit_until", 0) or 0
            if limit > now:
                acc["video_limit_until"] = datetime.fromtimestamp(limit).isoformat(timespec="minutes")
        batch = list(runner._batch)
        return {
            "name": runner.spec.name,
            "in_mode": in_mode,
            "running": runner.running,
            "stopping": runner.stopping,
            "retired": runner.retired,
            "batch": [{"id": j.asset_id, "status": j.status, "sec": int(now - j.started_at) if j.started_at else 0} for j in batch],
            "batch_age_sec": int(now - runner._batch_started) if batch and runner._batch_started else 0,
            "poll_state": runner._poll_state,
            "account": acc,
        }

    # ---------- lệnh ----------

    def _screenshot(self) -> dict[str, Any]:
        path = live_dir() / "screenshot.png"
        ok = self.window.grab().save(str(path), "PNG")
        return {"ok": bool(ok), "path": str(path), "page": self._page_name()}

    def _show(self, page: str) -> dict[str, Any]:
        w = self.window
        pages = {
            "search": w._show_search_page, "veo3": w._show_video_page, "muse": w._show_muse_page,
            "muse_login": lambda: w._show_muse_login_page(True, False), "meta_login": lambda: w._show_meta_login_page(True, False),
            "envato": lambda: w._show_envato_page(True, False), "flow": lambda: w._show_google_flow_page(True, False),
        }
        if page not in pages:
            return {"ok": False, "error": f"page phải là một trong {sorted(pages)}"}
        pages[page]()
        return {"ok": True, "page": self._page_name()}

    def _muse_start(self, csv: str) -> dict[str, Any]:
        w = self.window
        page = w.muse_page
        if w.chat_video.running:
            return {"ok": False, "error": "đang chạy rồi"}
        if csv:
            page.load_csv(str(Path(csv).resolve()))
        if not getattr(page, "jobs", None):
            return {"ok": False, "error": "chưa nạp CSV (truyền csv=...)"}
        jobs = page._pending_jobs()
        added = w.chat_video.enqueue(jobs) if jobs else 0
        w._show_muse_page()
        self.log.write("INFO", f"[điều khiển] Bắt đầu tạo {added} video")
        return {"ok": True, "enqueued": added, "mode": w.chat_video.mode}

    def _muse_stop(self) -> dict[str, Any]:
        self.window.muse_page._stop()
        self.log.write("INFO", "[điều khiển] Dừng tạo video")
        return {"ok": True, "running": self.window.chat_video.running}

    def _muse_retry_errors(self) -> dict[str, Any]:
        w = self.window
        jobs = [j for j in getattr(w.muse_page, "jobs", []) if j.status == "error" and not w.chat_video.is_queued(j)]
        added = w.chat_video.enqueue(jobs, allow_resubmit=True) if jobs else 0
        self.log.write("INFO", f"[điều khiển] Chạy lại {added} video lỗi")
        return {"ok": True, "enqueued": added}

    def _muse_mode(self, mode: str) -> dict[str, Any]:
        combo = self.window.muse_page.mode_combo
        index = combo.findData(mode)
        if index < 0:
            return {"ok": False, "error": f"mode phải là một trong {[combo.itemData(i) for i in range(combo.count())]}"}
        if self.window.chat_video.running:
            return {"ok": False, "error": "đang chạy, dừng trước khi đổi chế độ"}
        combo.setCurrentIndex(index)
        return {"ok": True, "mode": self.window.chat_video.mode}

    def _muse_batch(self, size: int) -> dict[str, Any]:
        spin = self.window.muse_page.batch_spin
        spin.setValue(size)
        return {"ok": True, "batch_size": self.window.chat_video.batch_size}

    def _muse_switch(self, lane: int, account: str) -> dict[str, Any]:
        w = self.window
        if not 1 <= lane <= len(w.muse_lanes):
            return {"ok": False, "error": f"lane 1..{len(w.muse_lanes)}"}
        manager = w.muse_lanes[lane - 1][2]
        runner = w.muse_lanes[lane - 1][3]
        if runner.running:
            return {"ok": False, "error": f"luồng {lane} đang chạy, dừng trước khi đổi tài khoản"}
        match = next(
            (a for a in manager.store.accounts if a.id == account or a.name.lower() == account.lower()), None
        )
        if match is None:
            return {"ok": False, "error": "không thấy tài khoản", "accounts": [{"id": a.id, "name": a.name} for a in manager.store.accounts]}
        manager.switch_to(match.id, "đổi qua điều khiển từ xa")
        return {"ok": True, "lane": lane, "account": match.name}

    def _eval(self, code: str) -> dict[str, Any]:
        """Chạy Python tùy ý trên luồng GUI (w = MainWindow, app = QApplication). Gán `result = ...` để trả về;
        nếu code là một biểu thức thì trả luôn giá trị của nó. Mọi print() được gom vào "output"."""
        import contextlib
        import io

        from PySide6.QtWidgets import QApplication

        scope: dict[str, Any] = {"w": self.window, "app": QApplication.instance(), "live": self, "result": None}
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            try:
                value = eval(compile(code, "<live>", "eval"), scope)  # noqa: S307 - chỉ localhost + token
            except SyntaxError:
                exec(compile(code, "<live>", "exec"), scope)  # noqa: S102
                value = scope.get("result")
        self.log.write("DIAG", f"[điều khiển] eval {code[:120]!r}")
        return {"ok": True, "result": repr(value) if not isinstance(value, (dict, list, str, int, float, bool, type(None))) else value,
                "output": out.getvalue()}

    def _muse_check_accounts(self) -> dict[str, Any]:
        manager = self.window.muse_accounts
        if self.window.chat_video.running or manager.busy:
            return {"ok": False, "error": "đang chạy hoặc đang kiểm tra"}
        manager.check_all()
        return {"ok": True, "message": "đang kiểm tra lần lượt, xem /status hoặc /log sau ít phút"}
