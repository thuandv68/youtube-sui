"""Spike S1–S2 cho YTS Bridge (VEO3): gọi window.ytsBridge trong iframe tool Flow.

File này chỉ phục vụ thử nghiệm, không được import vào workflow chính.
S1–S2 không tốn credit (S2 chỉ dùng tham số sai). S3 TỐN CREDIT: tạo 1 video thật.

Cách chạy (đóng app youtube-suite trước vì dùng chung profile google_flow_profile):
    python dev_scripts/spike_veo3_bridge.py
    python dev_scripts/spike_veo3_bridge.py --url "<URL tool ở mode=VIEW>"
    python dev_scripts/spike_veo3_bridge.py --s3 --exit
    python dev_scripts/spike_veo3_bridge.py --s3 --options '{"modelDisplayName": "Veo 3.1 - Fast"}'

S3: startVideo → poll getStatus → readChunk → ghi file vào data/spike_output → kiểm tra MP4 → release.

Ma trận tham số (TỐN CREDIT, Omni 4s, tối đa ~18 credit): chạy MATRIX_CASES, tối đa --concurrency job song song,
tải từng video và đọc độ phân giải/thời lượng/audio thật từ header MP4:
    python dev_scripts/spike_veo3_bridge.py --matrix --exit
    python dev_scripts/spike_veo3_bridge.py --matrix --cases omni_720p_4s,omni_1080p_4s

Nếu browser chưa đăng nhập Google Flow: đăng nhập trong cửa sổ, mở lại URL tool,
rồi bấm "Chạy S1–S2". Log DIAG ghi ra data/logs/spike/veo3_bridge_*.log và .json.
"""

from __future__ import annotations

import argparse
import base64
import json
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

APP_ROOT = Path(__file__).resolve().parents[1]
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtWebEngineCore import QWebEngineFrame, QWebEnginePage, QWebEngineProfile
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QLineEdit,
    QPushButton,
    QSplitter,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from app.paths import google_flow_profile_dir, user_data_dir
from app.settings_service import load_settings
from infrastructure.proxy.proxy_service import apply_app_proxy


DEFAULT_TOOL_URL = (
    "https://flow.google.com/project/1b70a44b-663c-4907-b39e-041384f247b0"
    "/tool/4792e94d-7973-4550-a9ef-e70b2166f054?mode=VIEW"
)
PROFILE_NAME = "FootageFinderGoogleFlowProfile"
FIND_TIMEOUT_SEC = 60
FIND_INTERVAL_MS = 2000
JS_TIMEOUT_MS = 8000
LOG_DIR = user_data_dir() / "logs" / "spike"
OUTPUT_DIR = user_data_dir() / "spike_output"
S3_POLL_MS = 5000
S3_TIMEOUT_SEC = 10 * 60
S3_CHUNK_CHARS = 1024 * 1024
S3_DEFAULT_OPTIONS: dict[str, Any] = {
    "prompt": (
        "A calm cinematic shot of a small wooden sailboat on a quiet lake at sunrise, "
        "soft golden light, gentle ripples, mist over the water."
    ),
    "modelDisplayName": "Omni 1.1 Flash",
    "aspectRatio": "16:9",
    "durationSeconds": 4,
    "resolution": "360p",
}
MIME_EXT = {"video/mp4": "mp4", "video/webm": "webm", "video/quicktime": "mov"}

MATRIX_PROMPT = (
    "A slow cinematic dolly shot through a sunlit bamboo forest, leaves swaying in the wind, "
    "soft rays of light, birds chirping."
)
MATRIX_JOB_TIMEOUT_SEC = 12 * 60
# (tên, options ghi đè lên prompt mặc định, kỳ vọng "ok" hoặc "error"). Credit theo AI Flow (gói Pro).
MATRIX_CASES: list[tuple[str, dict[str, Any], str]] = [
    ("omni_360p_4s_9x16", {"modelDisplayName": "Omni 1.1 Flash", "resolution": "360p", "durationSeconds": 4, "aspectRatio": "9:16"}, "ok"),
    ("omni_720p_4s", {"modelDisplayName": "Omni 1.1 Flash", "resolution": "720p", "durationSeconds": 4, "aspectRatio": "16:9"}, "ok"),
    ("omni_default_res_4s", {"modelDisplayName": "Omni 1.1 Flash", "durationSeconds": 4, "aspectRatio": "16:9"}, "ok"),
    ("omni_1080p_4s", {"modelDisplayName": "Omni 1.1 Flash", "resolution": "1080p", "durationSeconds": 4, "aspectRatio": "16:9"}, "error"),
]

# Chạy trong từng frame. Không gọi hàm nào của bridge, chỉ đọc thông tin.
PROBE_JS = r"""
(() => {
  const out = { href: "", origin: "", title: "", hasBridge: false, bridgeType: "",
                bridgeVersion: null, bridgeKeys: [], bodyAttr: null, childFrames: [], error: "" };
  try {
    out.href = String(location.href).slice(0, 300);
    out.origin = String(location.origin);
    out.title = String(document.title || "").slice(0, 120);
    out.bridgeType = typeof window.ytsBridge;
    out.hasBridge = !!window.ytsBridge && typeof window.ytsBridge === "object";
    if (out.hasBridge) {
      out.bridgeVersion = window.ytsBridge.version ?? null;
      out.bridgeKeys = Object.keys(window.ytsBridge);
    }
    out.bodyAttr = document.body ? document.body.getAttribute("data-yts-bridge") : null;
    out.childFrames = Array.from(document.querySelectorAll("iframe")).map((f) => {
      let host = "";
      try { host = new URL(f.src, location.href).host; } catch (e) {}
      return { host, sandbox: f.getAttribute("sandbox"), allow: f.getAttribute("allow"),
               w: f.clientWidth, h: f.clientHeight };
    });
  } catch (e) {
    out.error = String(e);
  }
  return JSON.stringify(out);
})()
"""

# S2: mỗi case là (tên, biểu thức gọi bridge, kỳ vọng). Kỳ vọng chỉ kiểm tra field có mặt.
S2_CASES: list[tuple[str, str, dict[str, Any]]] = [
    ("ping", "b.ping()", {"ok": True}),
    ("listJobs_before", "b.listJobs()", {"ok": True}),
    ("getStatus_not_found", "b.getStatus('__yts_spike_not_found__')", {"ok": False, "code": "NOT_FOUND"}),
    ("getStatus_empty_id", "b.getStatus('')", {"ok": False, "code": "BAD_ARGS"}),
    (
        "startVideo_missing_prompt",
        "b.startVideo('__yts_spike_bad__', { modelDisplayName: 'Omni 1.1 Flash', resolution: '360p', "
        "aspectRatio: '16:9', durationSeconds: 4 })",
        {"ok": False, "code": "BAD_ARGS"},
    ),
    (
        "startVideo_missing_model",
        "b.startVideo('__yts_spike_bad2__', { prompt: 'spike test' })",
        {"ok": False, "code": "BAD_ARGS"},
    ),
    ("startVideo_no_options", "b.startVideo('__yts_spike_bad3__')", {"ok": False, "code": "BAD_ARGS"}),
    ("startVideo_empty_id", "b.startVideo('', { prompt: 'x', modelDisplayName: 'y' })", {"ok": False, "code": "BAD_ARGS"}),
    ("startUpload_missing_base64", "b.startUpload('__yts_spike_up__', { mimeType: 'image/png' })",
     {"ok": False, "code": "BAD_ARGS"}),
    ("readChunk_bad_offset", "b.readChunk('__yts_spike_x__', -1, 10)", {"ok": False, "code": "BAD_ARGS"}),
    ("readChunk_not_found", "b.readChunk('__yts_spike_x__', 0, 10)", {"ok": False, "code": "NOT_FOUND"}),
    ("release_not_found", "b.release('__yts_spike_x__')", {"ok": False, "code": "NOT_FOUND"}),
    ("listJobs_after", "b.listJobs()", {"ok": True}),
]


def wrap_call(expr: str) -> str:
    """Bọc lời gọi bridge: bắt throw, phát hiện Promise, đo thời gian, trả JSON string."""
    return (
        "(() => { const t0 = performance.now(); const b = window.ytsBridge;"
        " if (!b) return JSON.stringify({ __threw: true, __error: 'ytsBridge missing' });"
        f" try {{ const r = {expr};"
        " const isPromise = !!r && typeof r.then === 'function';"
        " return JSON.stringify({ __threw: false, __isPromise: isPromise,"
        " __ms: +(performance.now() - t0).toFixed(2), result: isPromise ? null : r });"
        " } catch (e) { return JSON.stringify({ __threw: true,"
        " __error: String(e && e.name) + ': ' + String(e && e.message) }); } })()"
    )


class SpikeWindow(QWidget):
    """Cửa sổ spike: browser Flow + nút chạy + log DIAG."""

    def __init__(
        self,
        tool_url: str,
        proxy_note: str,
        s3_options: dict[str, Any] | None = None,
        auto_exit: bool = False,
        matrix_cases: list[tuple[str, dict[str, Any], str]] | None = None,
        concurrency: int = 3,
    ) -> None:
        super().__init__()
        self.tool_url = tool_url
        self.proxy_note = proxy_note
        self.s3_options = s3_options
        self.auto_exit = auto_exit
        self.s3: dict[str, Any] = {}
        self.matrix_cases = matrix_cases
        self.concurrency = max(1, concurrency)
        self.mx: dict[str, Any] = {}
        self.stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        self.log_path = LOG_DIR / f"veo3_bridge_{self.stamp}.log"
        self.report_path = LOG_DIR / f"veo3_bridge_{self.stamp}.json"
        self.report: dict[str, Any] = {}
        self.running = False
        self.find_deadline = 0.0
        self.pending_probes = 0
        self.probe_results: list[dict[str, Any]] = []
        self.bridge_frame: QWebEngineFrame | None = None
        self.bridge_path = ""
        self._round_id = 0.0

        self.setWindowTitle("Spike YTS Bridge (S1–S2)")
        self.resize(1400, 900)

        self.view = QWebEngineView()
        profile_dir = google_flow_profile_dir()
        self.profile = QWebEngineProfile(PROFILE_NAME, self.view)
        self.profile.setPersistentStoragePath(str(profile_dir))
        self.profile.setCachePath(str(profile_dir / "cache"))
        self.profile.setPersistentCookiesPolicy(QWebEngineProfile.ForcePersistentCookies)
        self.page = QWebEnginePage(self.profile, self.view)
        self.view.setPage(self.page)
        self.view.loadFinished.connect(self._on_load_finished)

        self.url_edit = QLineEdit(tool_url)
        open_btn = QPushButton("Mở URL")
        open_btn.clicked.connect(self._open_url)
        self.run_btn = QPushButton("Chạy S1–S3" if s3_options else "Chạy S1–S2")
        self.run_btn.clicked.connect(self.start_spike)
        top = QHBoxLayout()
        top.addWidget(self.url_edit, 1)
        top.addWidget(open_btn)
        top.addWidget(self.run_btn)

        self.log_view = QTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setStyleSheet("font-family: Consolas, monospace; font-size: 12px;")

        splitter = QSplitter(Qt.Orientation.Vertical)
        splitter.addWidget(self.view)
        splitter.addWidget(self.log_view)
        splitter.setSizes([560, 340])

        layout = QVBoxLayout(self)
        layout.addLayout(top)
        layout.addWidget(splitter, 1)

        self.diag("INFO", f"PySide6 {__import__('PySide6').__version__}, proxy: {proxy_note}")
        self.diag("INFO", f"Profile: {profile_dir}")
        self.diag("INFO", f"Log: {self.log_path}")
        self._auto_start = True
        self._open_url()

    # ---------- log ----------

    def diag(self, level: str, message: str) -> None:
        line = f"[{datetime.now().strftime('%H:%M:%S')}] DIAG {level} {message}"
        self.log_view.append(line)
        with self.log_path.open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")

    def save_report(self) -> None:
        self.report_path.write_text(json.dumps(self.report, ensure_ascii=False, indent=2), encoding="utf-8")

    # ---------- điều hướng ----------

    def _open_url(self) -> None:
        self.tool_url = self.url_edit.text().strip() or DEFAULT_TOOL_URL
        self.diag("INFO", f"Mở {self.tool_url}")
        self.view.load(QUrl(self.tool_url))

    def _on_load_finished(self, ok: bool) -> None:
        url = self.view.url().toString()
        self.diag("INFO", f"loadFinished ok={ok} url={url[:200]}")
        if "accounts.google.com" in url:
            self.diag("WARN", "Có vẻ chưa đăng nhập Google Flow. Đăng nhập trong cửa sổ rồi bấm 'Mở URL' và 'Chạy S1–S2'.")
            return
        if self._auto_start and "/tool/" in url:
            self._auto_start = False
            QTimer.singleShot(3000, self.start_spike)

    # ---------- S1: tìm frame có bridge ----------

    def start_spike(self) -> None:
        if self.running:
            self.diag("WARN", "Spike đang chạy, bỏ qua lần bấm này.")
            return
        self.running = True
        self.run_btn.setEnabled(False)
        self.report = {
            "started_at": datetime.now().isoformat(timespec="seconds"),
            "tool_url": self.tool_url,
            "page_url": self.view.url().toString(),
            "proxy": self.proxy_note,
            "s1": {},
            "s2": [],
        }
        self.bridge_frame = None
        self.find_deadline = time.monotonic() + FIND_TIMEOUT_SEC
        self.diag("INFO", "=== S1: liệt kê cây frame và tìm window.ytsBridge ===")
        self._probe_round()

    def _all_frames(self) -> list[tuple[str, QWebEngineFrame]]:
        """Duyệt cây frame, trả (đường dẫn, frame)."""
        out: list[tuple[str, QWebEngineFrame]] = []

        def walk(frame: QWebEngineFrame, path: str) -> None:
            out.append((path, frame))
            for i, child in enumerate(frame.children()):
                walk(child, f"{path}/{i}")

        walk(self.page.mainFrame(), "main")
        return out

    def _probe_round(self) -> None:
        frames = self._all_frames()
        self.probe_results = []
        self.pending_probes = len(frames)
        round_id = time.monotonic()
        self._round_id = round_id
        for path, frame in frames:
            info = {
                "path": path,
                "qt_url": frame.url().toString()[:300],
                "qt_name": frame.name(),
                "qt_html_name": frame.htmlName(),
                "qt_valid": frame.isValid(),
                "qt_size": [frame.size().width(), frame.size().height()],
            }
            self._run_in_frame(frame, PROBE_JS, lambda raw, info=info, frame=frame, rid=round_id: self._on_probe(rid, info, frame, raw))

    def _run_in_frame(self, frame: QWebEngineFrame, script: str, callback: Callable[[Any], None]) -> None:
        """runJavaScript có timeout: callback nhận None nếu frame không trả lời."""
        done = {"v": False}

        def finish(result: Any) -> None:
            if done["v"]:
                return
            done["v"] = True
            callback(result)

        QTimer.singleShot(JS_TIMEOUT_MS, lambda: finish(None))
        try:
            frame.runJavaScript(script, 0, finish)
        except Exception as exc:  # noqa: BLE001 - spike cần ghi mọi lỗi
            self.diag("ERROR", f"runJavaScript lỗi: {exc!r}")
            finish(None)

    def _on_probe(self, rid: float, info: dict[str, Any], frame: QWebEngineFrame, raw: Any) -> None:
        if rid != self._round_id:
            return
        if raw is None:
            info["js"] = None
            info["js_note"] = "không trả lời (timeout hoặc frame bị hủy)"
        else:
            try:
                info["js"] = json.loads(raw)
            except (TypeError, ValueError):
                info["js"] = {"raw": str(raw)[:300]}
        self.probe_results.append(info)
        if info.get("js") and info["js"].get("hasBridge") and self.bridge_frame is None:
            self.bridge_frame = frame
            self.bridge_path = info["path"]
        self.pending_probes -= 1
        if self.pending_probes == 0:
            self._finish_probe_round()

    def _finish_probe_round(self) -> None:
        self.probe_results.sort(key=lambda x: x["path"])
        if self.bridge_frame is not None or time.monotonic() >= self.find_deadline:
            for info in self.probe_results:
                js = info.get("js") or {}
                self.diag(
                    "INFO",
                    f"frame {info['path']} valid={info['qt_valid']} size={info['qt_size']} "
                    f"qt_url={info['qt_url'][:120]} origin={js.get('origin')} "
                    f"title={js.get('title')!r} bridge={js.get('bridgeType')} "
                    f"bodyAttr={js.get('bodyAttr')} {info.get('js_note', '')}",
                )
                for child in js.get("childFrames") or []:
                    self.diag("INFO", f"    iframe host={child['host']} sandbox={child['sandbox']!r} size={child['w']}x{child['h']}")
            self.report["s1"] = {
                "frames": self.probe_results,
                "bridge_path": self.bridge_path if self.bridge_frame else None,
            }
            if self.bridge_frame is None:
                self.report["s1"]["pass"] = False
                self.diag("FAIL", f"S1 THẤT BẠI: không thấy window.ytsBridge trong {len(self.probe_results)} frame sau {FIND_TIMEOUT_SEC}s.")
                self._finish()
                return
            bridge_info = next(x for x in self.probe_results if x["path"] == self.bridge_path)
            self.report["s1"]["pass"] = True
            self.diag(
                "PASS",
                f"S1: tìm thấy ytsBridge ở frame {self.bridge_path}, version={bridge_info['js'].get('bridgeVersion')}, "
                f"keys={bridge_info['js'].get('bridgeKeys')}",
            )
            self._run_s2(0)
            return
        remain = int(self.find_deadline - time.monotonic())
        self.diag("INFO", f"Chưa thấy bridge trong {len(self.probe_results)} frame, thử lại (còn {remain}s)...")
        QTimer.singleShot(FIND_INTERVAL_MS, self._probe_round)

    # ---------- S2: hành vi bridge ----------

    def _run_s2(self, index: int) -> None:
        if index == 0:
            self.diag("INFO", "=== S2: gọi bridge với tham số sai (không tốn credit) ===")
        if index >= len(S2_CASES):
            self._after_s2()
            return
        name, expr, expect = S2_CASES[index]
        assert self.bridge_frame is not None
        self._run_in_frame(self.bridge_frame, wrap_call(expr), lambda raw: self._on_s2(index, name, expr, expect, raw))

    def _on_s2(self, index: int, name: str, expr: str, expect: dict[str, Any], raw: Any) -> None:
        entry: dict[str, Any] = {"name": name, "call": expr, "expect": expect}
        if raw is None:
            entry.update(pass_=False, note="không trả lời")
        else:
            data = json.loads(raw)
            entry["raw"] = data
            result = data.get("result")
            problems = []
            if data.get("__threw"):
                problems.append(f"throw: {data.get('__error')}")
            if data.get("__isPromise"):
                problems.append("trả về Promise (phải đồng bộ)")
            if not isinstance(result, dict):
                problems.append("kết quả không phải object")
            else:
                for key, value in expect.items():
                    if result.get(key) != value:
                        problems.append(f"{key}={result.get(key)!r} (kỳ vọng {value!r})")
                if "code" not in result:
                    problems.append("thiếu field code")
            if name == "listJobs_after" and isinstance(result, dict):
                ids = [j.get("jobId") for j in result.get("data") or []]
                spike_ids = [i for i in ids if str(i).startswith("__yts_spike")]
                if spike_ids:
                    problems.append(f"job spike bị tạo (đã gọi SDK?): {spike_ids}")
            entry["pass_"] = not problems
            entry["problems"] = problems
        self.report["s2"].append(entry)
        level = "PASS" if entry["pass_"] else "FAIL"
        detail = json.dumps((entry.get("raw") or {}).get("result"), ensure_ascii=False)[:300]
        ms = (entry.get("raw") or {}).get("__ms")
        self.diag(level, f"S2 {name}: {detail} ({ms} ms) {'; '.join(entry.get('problems', [])) or entry.get('note', '')}")
        self._run_s2(index + 1)

    # ---------- S3: tạo 1 video thật và tải về (TỐN CREDIT) ----------

    def _after_s2(self) -> None:
        s2 = self.report.get("s2") or []
        if self.matrix_cases and all(e.get("pass_") for e in s2):
            self._mx_start()
            return
        if not self.s3_options:
            self._finish()
            return
        if not all(e.get("pass_") for e in s2):
            self.diag("WARN", "S2 chưa PASS nên bỏ qua S3 để không tốn credit vô ích.")
            self._finish()
            return
        job_id = f"spike_s3_{self.stamp}"
        self.s3 = {"job_id": job_id, "options": self.s3_options, "polls": 0, "status_log": []}
        self.report["s3"] = self.s3
        self.diag("INFO", "=== S3: tạo 1 video thật (TỐN CREDIT) ===")
        self.diag("INFO", f"S3 jobId={job_id} options={json.dumps(self.s3_options, ensure_ascii=False)}")
        self.s3_t0 = time.monotonic()
        expr = f"b.startVideo({json.dumps(job_id)}, {json.dumps(self.s3_options, ensure_ascii=False)})"
        self._run_in_frame(self.bridge_frame, wrap_call(expr), self._on_s3_started)

    def _call_result(self, raw: Any) -> dict[str, Any] | None:
        """Giải JSON từ wrap_call; None nếu frame không trả lời hoặc bridge throw."""
        if raw is None:
            return None
        data = json.loads(raw)
        if data.get("__threw"):
            self.diag("ERROR", f"bridge throw: {data.get('__error')}")
            return None
        return data.get("result")

    def _on_s3_started(self, raw: Any) -> None:
        result = self._call_result(raw)
        self.s3["start_result"] = result
        self.diag("INFO", f"S3 startVideo → {json.dumps(result, ensure_ascii=False)[:300]}")
        if not result or not result.get("ok"):
            self._s3_fail("startVideo không OK")
            return
        self.s3_last_status = ""
        QTimer.singleShot(S3_POLL_MS, self._s3_poll)

    def _s3_poll(self) -> None:
        elapsed = time.monotonic() - self.s3_t0
        if elapsed > S3_TIMEOUT_SEC:
            self._s3_fail(f"quá {S3_TIMEOUT_SEC}s vẫn chưa xong (job vẫn có thể đang chạy trong Flow)")
            return
        expr = f"b.getStatus({json.dumps(self.s3['job_id'])})"
        self._run_in_frame(self.bridge_frame, wrap_call(expr), self._on_s3_status)

    def _on_s3_status(self, raw: Any) -> None:
        elapsed = round(time.monotonic() - self.s3_t0, 1)
        self.s3["polls"] += 1
        result = self._call_result(raw)
        if result is None:
            self.diag("WARN", f"S3 getStatus không trả lời ở {elapsed}s, poll lại.")
            QTimer.singleShot(S3_POLL_MS, self._s3_poll)
            return
        data = result.get("data") or {}
        status = data.get("status") or result.get("code")
        if status != self.s3_last_status or self.s3["polls"] % 6 == 0:
            self.diag("INFO", f"S3 {elapsed}s status={status} {json.dumps(data, ensure_ascii=False)[:300]}")
            self.s3["status_log"].append({"t": elapsed, "status": status})
            self.s3_last_status = status
        if status == "running":
            QTimer.singleShot(S3_POLL_MS, self._s3_poll)
            return
        self.s3["final_status"] = data
        self.s3["generate_seconds"] = elapsed
        if status != "done":
            err = data.get("error") or {}
            self.s3["sdk_error"] = err
            self._s3_fail(f"job lỗi: name={err.get('name')!r} message={err.get('message')!r}")
            return
        self.diag(
            "PASS",
            f"S3 video xong sau {elapsed}s: mediaId={data.get('mediaId')} mimeType={data.get('mimeType')} "
            f"base64Length={data.get('base64Length')}",
        )
        self.s3_chunks: list[str] = []
        self.s3_read_t0 = time.monotonic()
        self._s3_read(0)

    def _s3_read(self, offset: int) -> None:
        expr = f"b.readChunk({json.dumps(self.s3['job_id'])}, {offset}, {S3_CHUNK_CHARS})"
        self._run_in_frame(self.bridge_frame, wrap_call(expr), lambda raw: self._on_s3_chunk(offset, raw))

    def _on_s3_chunk(self, offset: int, raw: Any) -> None:
        result = self._call_result(raw)
        if not result or not result.get("ok"):
            self._s3_fail(f"readChunk offset={offset} lỗi: {json.dumps(result, ensure_ascii=False)[:300]}")
            return
        data = result["data"]
        chunk = data.get("chunk") or ""
        total = int(data.get("total") or 0)
        self.s3_chunks.append(chunk)
        next_offset = offset + len(chunk)
        if chunk and next_offset < total:
            self._s3_read(next_offset)
            return
        read_seconds = round(time.monotonic() - self.s3_read_t0, 2)
        b64 = "".join(self.s3_chunks)
        self.s3.update(read_seconds=read_seconds, chunks=len(self.s3_chunks), base64_chars=len(b64), total_reported=total)
        self.diag("INFO", f"S3 đọc {len(self.s3_chunks)} chunk, {len(b64)}/{total} ký tự base64 trong {read_seconds}s")
        if len(b64) != total:
            self._s3_fail("số ký tự đọc được khác total")
            return
        try:
            payload = base64.b64decode(b64, validate=True)
        except ValueError as exc:
            self._s3_fail(f"base64 decode lỗi: {exc}")
            return
        mime = (self.s3.get("final_status") or {}).get("mimeType") or ""
        ext = MIME_EXT.get(mime, "bin")
        OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
        out_path = OUTPUT_DIR / f"{self.s3['job_id']}.{ext}"
        tmp_path = out_path.with_name(out_path.name + ".part")
        tmp_path.write_bytes(payload)
        tmp_path.replace(out_path)
        check = inspect_mp4(payload)
        self.s3.update(output=str(out_path), bytes=len(payload), mp4_check=check)
        self.diag("PASS" if check["ok"] else "FAIL", f"S3 ghi {out_path} ({len(payload)} bytes), kiểm tra MP4: {check}")
        expr = f"b.release({json.dumps(self.s3['job_id'])})"
        self._run_in_frame(self.bridge_frame, wrap_call(expr), self._on_s3_released)

    def _on_s3_released(self, raw: Any) -> None:
        result = self._call_result(raw)
        self.s3["release_result"] = result
        self.diag("INFO", f"S3 release → {json.dumps(result, ensure_ascii=False)}")
        expr = f"b.readChunk({json.dumps(self.s3['job_id'])}, 0, 10)"
        self._run_in_frame(self.bridge_frame, wrap_call(expr), self._on_s3_after_release)

    def _on_s3_after_release(self, raw: Any) -> None:
        result = self._call_result(raw)
        self.s3["read_after_release"] = result
        released_ok = bool(result) and result.get("code") == "NOT_FOUND"
        self.diag("PASS" if released_ok else "FAIL", f"S3 readChunk sau release → {json.dumps(result, ensure_ascii=False)}")
        self.s3["pass"] = bool((self.s3.get("mp4_check") or {}).get("ok")) and released_ok
        self._finish()

    def _s3_fail(self, reason: str) -> None:
        self.s3["pass"] = False
        self.s3["fail_reason"] = reason
        self.diag("FAIL", f"S3 THẤT BẠI: {reason}")
        self._finish()

    # ---------- Ma trận tham số (TỐN CREDIT) ----------

    def _mx_start(self) -> None:
        out_dir = OUTPUT_DIR / f"matrix_{self.stamp}"
        out_dir.mkdir(parents=True, exist_ok=True)
        self.mx = {
            "out_dir": str(out_dir),
            "concurrency": self.concurrency,
            "pending": [c[0] for c in self.matrix_cases],
            "cases": {
                name: {"name": name, "options": {"prompt": MATRIX_PROMPT, **opts}, "expect": expect, "state": "pending"}
                for name, opts, expect in self.matrix_cases
            },
            "download_queue": [],
            "downloading": False,
        }
        self.report["matrix"] = self.mx
        self.mx_t0 = time.monotonic()
        self.diag("INFO", f"=== MATRIX: {len(self.matrix_cases)} case, song song tối đa {self.concurrency} (TỐN CREDIT) ===")
        self._mx_fill()
        QTimer.singleShot(S3_POLL_MS, self._mx_poll)

    def _mx_running(self) -> list[dict[str, Any]]:
        return [c for c in self.mx["cases"].values() if c["state"] == "running"]

    def _mx_fill(self) -> None:
        while self.mx["pending"] and len(self._mx_running()) + self._mx_submitting() < self.concurrency:
            name = self.mx["pending"].pop(0)
            case = self.mx["cases"][name]
            case["state"] = "submitting"
            case["job_id"] = f"mx_{self.stamp}_{name}"
            case["submit_t"] = round(time.monotonic() - self.mx_t0, 1)
            self.diag("INFO", f"MX submit {name} options={json.dumps(case['options'], ensure_ascii=False)}")
            expr = f"b.startVideo({json.dumps(case['job_id'])}, {json.dumps(case['options'], ensure_ascii=False)})"
            self._run_in_frame(self.bridge_frame, wrap_call(expr), lambda raw, name=name: self._mx_on_started(name, raw))

    def _mx_submitting(self) -> int:
        return sum(1 for c in self.mx["cases"].values() if c["state"] == "submitting")

    def _mx_on_started(self, name: str, raw: Any) -> None:
        case = self.mx["cases"][name]
        result = self._call_result(raw)
        case["start_result"] = result
        if not result or not result.get("ok"):
            case["state"] = "failed"
            case["error"] = {"stage": "start", "result": result}
            self.diag("WARN", f"MX {name} startVideo không OK: {json.dumps(result, ensure_ascii=False)}")
            self._mx_fill()
            self._mx_maybe_done()
            return
        case["state"] = "running"

    def _mx_poll(self) -> None:
        self._run_in_frame(self.bridge_frame, wrap_call("b.listJobs()"), self._mx_on_list)

    def _mx_on_list(self, raw: Any) -> None:
        result = self._call_result(raw)
        now = round(time.monotonic() - self.mx_t0, 1)
        if result is None or not result.get("ok"):
            self.diag("WARN", f"MX listJobs lỗi ở {now}s: {json.dumps(result, ensure_ascii=False)[:200]}")
        else:
            by_id = {j.get("jobId"): j for j in result.get("data") or []}
            for case in self._mx_running():
                job = by_id.get(case["job_id"])
                if job is None:
                    continue
                if job.get("status") == "running":
                    if now - case["submit_t"] > MATRIX_JOB_TIMEOUT_SEC:
                        case["state"] = "timeout"
                        self.diag("FAIL", f"MX {case['name']} quá {MATRIX_JOB_TIMEOUT_SEC}s vẫn running")
                    continue
                case["status"] = job
                case["done_t"] = now
                if job.get("startedAt") and job.get("finishedAt"):
                    case["generate_seconds"] = round((job["finishedAt"] - job["startedAt"]) / 1000, 1)
                if job.get("status") == "done":
                    case["state"] = "generated"
                    self.diag("INFO", f"MX {case['name']} xong sau {case.get('generate_seconds')}s, base64Length={job.get('base64Length')}")
                    self.mx["download_queue"].append(case["name"])
                else:
                    case["state"] = "failed"
                    case["error"] = job.get("error")
                    self.diag("INFO", f"MX {case['name']} lỗi SDK sau {case.get('generate_seconds')}s: {json.dumps(job.get('error'), ensure_ascii=False)}")
        self._mx_fill()
        self._mx_download_next()
        if not self._mx_maybe_done():
            QTimer.singleShot(S3_POLL_MS, self._mx_poll)

    def _mx_download_next(self) -> None:
        if self.mx["downloading"] or not self.mx["download_queue"]:
            return
        name = self.mx["download_queue"].pop(0)
        self.mx["downloading"] = True
        self.mx_chunks: list[str] = []
        self._mx_read(name, 0)

    def _mx_read(self, name: str, offset: int) -> None:
        job_id = self.mx["cases"][name]["job_id"]
        expr = f"b.readChunk({json.dumps(job_id)}, {offset}, {S3_CHUNK_CHARS})"
        self._run_in_frame(self.bridge_frame, wrap_call(expr), lambda raw: self._mx_on_chunk(name, offset, raw))

    def _mx_on_chunk(self, name: str, offset: int, raw: Any) -> None:
        case = self.mx["cases"][name]
        result = self._call_result(raw)
        if not result or not result.get("ok"):
            case["state"] = "download_failed"
            case["error"] = {"stage": "readChunk", "offset": offset, "result": result}
            self.diag("FAIL", f"MX {name} readChunk offset={offset} lỗi: {json.dumps(result, ensure_ascii=False)[:200]}")
            self._mx_after_download()
            return
        data = result["data"]
        chunk = data.get("chunk") or ""
        total = int(data.get("total") or 0)
        self.mx_chunks.append(chunk)
        if chunk and offset + len(chunk) < total:
            self._mx_read(name, offset + len(chunk))
            return
        payload = base64.b64decode("".join(self.mx_chunks), validate=True)
        ext = MIME_EXT.get((case.get("status") or {}).get("mimeType") or "", "bin")
        out_path = Path(self.mx["out_dir"]) / f"{name}.{ext}"
        tmp_path = out_path.with_name(out_path.name + ".part")
        tmp_path.write_bytes(payload)
        tmp_path.replace(out_path)
        info = inspect_mp4(payload)
        case.update(state="downloaded", output=str(out_path), bytes=len(payload), mp4=info)
        self.diag(
            "PASS" if info["ok"] else "FAIL",
            f"MX {name} tải {len(payload)} bytes → {info.get('width')}x{info.get('height')}, "
            f"{info.get('duration')}s, audio={info.get('has_audio')}, boxes={info['boxes']}",
        )
        job_id = case["job_id"]
        self._run_in_frame(self.bridge_frame, wrap_call(f"b.release({json.dumps(job_id)})"), lambda raw: self._mx_after_download())

    def _mx_after_download(self) -> None:
        self.mx["downloading"] = False
        self._mx_download_next()
        self._mx_maybe_done()

    def _mx_maybe_done(self) -> bool:
        active = {"pending", "submitting", "running", "generated"}
        if self.mx["pending"] or any(c["state"] in active for c in self.mx["cases"].values()) or self.mx["downloading"]:
            return False
        if self.mx.get("finished"):
            return True
        self.mx["finished"] = True
        self.mx["total_seconds"] = round(time.monotonic() - self.mx_t0, 1)
        self.diag("INFO", f"=== MATRIX tổng hợp (tổng {self.mx['total_seconds']}s) ===")
        all_match = True
        for name, _, expect in self.matrix_cases:
            c = self.mx["cases"][name]
            got = "ok" if c["state"] == "downloaded" and (c.get("mp4") or {}).get("ok") else "error"
            match = got == expect
            all_match &= match
            c["matches_expectation"] = match
            opts = c["options"]
            mp4 = c.get("mp4") or {}
            err = c.get("error")
            err_text = json.dumps(err, ensure_ascii=False)[:220] if err else ""
            self.diag(
                "PASS" if match else "FAIL",
                f"MX {name:22} model={opts.get('modelDisplayName')!r} res={opts.get('resolution', '(mặc định)')} "
                f"dur={opts.get('durationSeconds')} ar={opts.get('aspectRatio')} → kỳ vọng {expect}, thực tế {got}; "
                f"gen={c.get('generate_seconds')}s file={mp4.get('width')}x{mp4.get('height')} {mp4.get('duration')}s "
                f"audio={mp4.get('has_audio')} {c.get('bytes', '')}B {err_text}",
            )
        self.mx["all_match"] = all_match
        self._finish()
        return True

    def _finish(self) -> None:
        s2 = self.report.get("s2") or []
        s2_pass = bool(s2) and all(e.get("pass_") for e in s2)
        self.report["s2_pass"] = s2_pass
        self.report["finished_at"] = datetime.now().isoformat(timespec="seconds")
        self.save_report()
        s1_ok = self.report.get("s1", {}).get("pass")
        self.diag(
            "RESULT",
            f"S1={'PASS' if s1_ok else 'FAIL'} S2={'PASS' if s2_pass else ('FAIL' if s2 else 'SKIP')} "
            f"({sum(1 for e in s2 if e.get('pass_'))}/{len(S2_CASES)} case)"
            + (f" S3={'PASS' if self.s3.get('pass') else 'FAIL'}" if self.s3_options and self.s3 else "")
            + (f" MATRIX={'PASS' if self.mx.get('all_match') else 'FAIL'}" if self.matrix_cases else "")
            + f". Report: {self.report_path}",
        )
        self.running = False
        self.run_btn.setEnabled(True)
        if self.auto_exit:
            QTimer.singleShot(1500, QApplication.instance().quit)


def inspect_mp4(payload: bytes) -> dict[str, Any]:
    """Duyệt box cấp cao nhất của MP4: cần ftyp đầu file, có moov và mdat, box khớp độ dài file."""
    boxes: list[str] = []
    pos = 0
    size_ok = True
    while pos + 8 <= len(payload):
        size = int.from_bytes(payload[pos:pos + 4], "big")
        kind = payload[pos + 4:pos + 8].decode("latin-1")
        header = 8
        if size == 1 and pos + 16 <= len(payload):
            size = int.from_bytes(payload[pos + 8:pos + 16], "big")
            header = 16
        elif size == 0:
            size = len(payload) - pos
        if size < header or pos + size > len(payload):
            size_ok = False
            boxes.append(f"{kind}!")
            break
        boxes.append(kind)
        pos += size
    ok = bool(boxes) and boxes[0] == "ftyp" and "moov" in boxes and "mdat" in boxes and size_ok and pos == len(payload)
    brand = payload[8:12].decode("latin-1") if len(payload) >= 12 else ""
    info: dict[str, Any] = {"ok": ok, "boxes": boxes[:12], "brand": brand}
    try:
        info.update(read_mp4_tracks(payload))
    except (ValueError, IndexError) as exc:
        info["track_error"] = str(exc)
    return info


def iter_boxes(buf: bytes, start: int, end: int):
    """Sinh (type, vị trí payload, vị trí kết thúc) của các box con trong [start, end)."""
    pos = start
    while pos + 8 <= end:
        size = int.from_bytes(buf[pos:pos + 4], "big")
        kind = buf[pos + 4:pos + 8].decode("latin-1")
        header = 8
        if size == 1:
            size = int.from_bytes(buf[pos + 8:pos + 16], "big")
            header = 16
        elif size == 0:
            size = end - pos
        if size < header:
            raise ValueError(f"box {kind} size {size} lỗi")
        yield kind, pos + header, pos + size
        pos += size


def read_mp4_tracks(buf: bytes) -> dict[str, Any]:
    """Đọc thời lượng (mvhd), kích thước video (tkhd) và loại track (hdlr) từ moov."""
    out: dict[str, Any] = {"tracks": []}
    for kind, body, end in iter_boxes(buf, 0, len(buf)):
        if kind != "moov":
            continue
        for k2, b2, e2 in iter_boxes(buf, body, end):
            if k2 == "mvhd":
                version = buf[b2]
                if version == 1:
                    timescale = int.from_bytes(buf[b2 + 20:b2 + 24], "big")
                    duration = int.from_bytes(buf[b2 + 24:b2 + 32], "big")
                else:
                    timescale = int.from_bytes(buf[b2 + 12:b2 + 16], "big")
                    duration = int.from_bytes(buf[b2 + 16:b2 + 20], "big")
                out["duration"] = round(duration / timescale, 3) if timescale else None
            elif k2 == "trak":
                track: dict[str, Any] = {}
                for k3, b3, e3 in iter_boxes(buf, b2, e2):
                    if k3 == "tkhd":
                        track["width"] = int.from_bytes(buf[e3 - 8:e3 - 4], "big") >> 16
                        track["height"] = int.from_bytes(buf[e3 - 4:e3], "big") >> 16
                    elif k3 == "mdia":
                        for k4, b4, _e4 in iter_boxes(buf, b3, e3):
                            if k4 == "hdlr":
                                track["handler"] = buf[b4 + 8:b4 + 12].decode("latin-1")
                out["tracks"].append(track)
    video = next((t for t in out["tracks"] if t.get("handler") == "vide"), {})
    out["width"] = video.get("width")
    out["height"] = video.get("height")
    out["has_audio"] = any(t.get("handler") == "soun" for t in out["tracks"])
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description="Spike YTS Bridge S1–S3")
    parser.add_argument("--url", default=DEFAULT_TOOL_URL, help="URL tool YTS Bridge ở mode=VIEW")
    parser.add_argument("--s3", action="store_true", help="Chạy thêm S3: tạo 1 video thật (TỐN CREDIT)")
    parser.add_argument("--options", help="JSON options cho startVideo, ghi đè từng key của mặc định")
    parser.add_argument("--exit", action="store_true", help="Tự đóng cửa sổ khi xong")
    parser.add_argument("--matrix", action="store_true", help="Chạy ma trận tham số MATRIX_CASES (TỐN CREDIT)")
    parser.add_argument("--cases", help="Chỉ chạy các case matrix này, phân tách bằng dấu phẩy")
    parser.add_argument("--concurrency", type=int, default=3, help="Số job matrix chạy song song")
    args = parser.parse_args()
    s3_options = None
    if args.s3:
        s3_options = dict(S3_DEFAULT_OPTIONS)
        if args.options:
            s3_options.update(json.loads(args.options))
    proxy_note = apply_app_proxy(load_settings())
    app = QApplication(sys.argv[:1])
    matrix_cases = None
    if args.matrix:
        wanted = [x.strip() for x in (args.cases or "").split(",") if x.strip()]
        matrix_cases = [c for c in MATRIX_CASES if not wanted or c[0] in wanted]
        unknown = set(wanted) - {c[0] for c in MATRIX_CASES}
        if unknown:
            parser.error(f"case không tồn tại: {sorted(unknown)}")
    window = SpikeWindow(args.url, proxy_note, s3_options, args.exit, matrix_cases, args.concurrency)
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
