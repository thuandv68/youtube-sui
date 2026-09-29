"""E2E thật: tạo 1 video VEO3 qua Flow bằng đúng các thành phần của app (TỐN CREDIT).

Chỉ phục vụ kiểm thử thủ công, không import vào workflow chính. Đóng app youtube-suite trước
(dùng chung profile Google Flow). Dựng giống ui/main_window.py: profile Google Flow của app,
apply_chrome_identity, proxy theo Settings, FlowBridgeClient + VideoRunner, URL tool đã lưu.

Cấu hình kiểm thử: 1 video, không chạy hàng loạt, không tự thử lại:
  - auto_cooldown tắt: Flow từ chối ("bất thường"/không trả video) thì DỪNG hẳn;
  - auto_reconnect tắt; không lưu hàng đợi (inflight vẫn ghi để tránh tạo trùng).
Chưa đăng nhập Google Flow → in LOGIN_REQUIRED và thoát.

    python dev_scripts/e2e_veo3_one_video.py
    python dev_scripts/e2e_veo3_one_video.py --model "Omni 1.1 Flash" --duration 4 --prompt "..."
    # 1 dòng chưa xong đầu tiên của CSV thật, cấu hình video đã lưu trong app (ghi file/CSV thật):
    python dev_scripts/e2e_veo3_one_video.py --csv "D:/.../script.csv"
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QTimer  # noqa: E402
from PySide6.QtWebEngineWidgets import QWebEngineView  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from app.paths import google_flow_profile_dir, user_data_dir  # noqa: E402
from app.settings_service import load_settings  # noqa: E402
from features.generation.application.video_runner import VideoRunner  # noqa: E402
from features.generation.domain.models import (  # noqa: E402
    JOB_DONE,
    JOB_PENDING,
    GenerationFeatures,
    VideoSettings,
    estimate_credits,
)
from features.generation.domain.mp4_probe import inspect_mp4  # noqa: E402
from features.generation.project import job_store  # noqa: E402
from features.generation.project.csv_loader import load_veo3_jobs  # noqa: E402
from infrastructure.browser.controller import BrowserController  # noqa: E402
from infrastructure.browser.identity import apply_chrome_identity  # noqa: E402
from infrastructure.proxy.proxy_service import apply_app_proxy  # noqa: E402
from providers.google_flow.bridge_client import BRIDGE_NOT_LOGGED_IN, FlowBridgeClient  # noqa: E402

DEFAULT_PROMPT = "A calm lake at sunrise, gentle mist over the water, slow cinematic camera pan, natural light"
OVERALL_TIMEOUT_SEC = 12 * 60


def out(tag: str, message: str) -> None:
    print(f"{datetime.now():%H:%M:%S} {tag:<8} {message}", flush=True)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", default="Omni 1.1 Flash")
    parser.add_argument("--duration", type=int, default=4)
    parser.add_argument("--prompt", default=DEFAULT_PROMPT)
    parser.add_argument("--csv", default="", help="CSV thật: tạo dòng chưa xong đầu tiên với cấu hình đã lưu")
    args = parser.parse_args()

    app_settings = load_settings()
    apply_app_proxy(app_settings)
    app = QApplication(sys.argv)

    view = QWebEngineView()
    flow_browser = BrowserController(view, google_flow_profile_dir(), profile_name="FootageFinderGoogleFlowProfile")
    flow_browser.apply_settings(app_settings)
    apply_chrome_identity(flow_browser.profile)
    bridge = FlowBridgeClient(flow_browser.profile)
    runner = VideoRunner(bridge)
    bridge.page_reset.connect(runner.on_bridge_reset)
    runner.set_options(GenerationFeatures(bridge_pairing=True, auto_reconnect=False, queue_persistence=False, auto_cooldown=False))

    saved_settings, tool_url = job_store.load_generation_settings()
    if args.csv:
        csv_path = Path(args.csv)
        pending = [job for job in load_veo3_jobs(csv_path) if job.status == JOB_PENDING]
        if not pending:
            out("RESULT", "CSV không còn dòng veo3 nào chưa xong")
            return 1
        jobs = pending[:1]
        asset_id = jobs[0].asset_id
        settings = VideoSettings(model=saved_settings.model, duration=saved_settings.duration, delay_min=0, delay_max=0).normalized()
    else:
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        asset_id = f"E2E_{stamp}"
        project = user_data_dir() / "e2e_veo3" / stamp
        project.mkdir(parents=True, exist_ok=True)
        csv_path = project / "e2e.csv"
        with csv_path.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=["asset_id", "item_type", "visual_query", "provider", "path"])
            writer.writeheader()
            writer.writerow({"asset_id": asset_id, "item_type": "veo3", "visual_query": args.prompt})
        settings = VideoSettings(model=args.model, duration=args.duration, delay_min=0, delay_max=0).normalized()
        jobs = load_veo3_jobs(csv_path)
    runner.set_project(csv_path)
    out("INFO", f"CSV {csv_path} · asset {asset_id} · {settings.model} {settings.duration}s {settings.resolution}"
        f" · ước tính {estimate_credits(1, settings)} credit · tool {tool_url}")
    out("INFO", f"log VEO3: {runner.logger.log_path}")

    state = {"login": False, "cooldown": "", "started": time.monotonic(), "exit": 1}
    bridge.state_changed.connect(lambda s, m: out("BRIDGE", f"{s}: {m}"))
    runner.log_message.connect(lambda level, m: out(level, m))
    runner.alert.connect(lambda level, m: out("ALERT", f"{level} {m}"))

    def on_bridge_state(s: str, m: str) -> None:
        if s == BRIDGE_NOT_LOGGED_IN:
            state["login"] = True

    def on_cooldown(cooling: bool, reason: str) -> None:
        if cooling:
            state["cooldown"] = reason
            out("COOLDOWN", f"Flow từ chối: {reason}. Kiểm thử không tự nghỉ/thử lại → dừng.")
            runner.stop()

    def on_running(running: bool) -> None:
        if not running:
            QTimer.singleShot(500, app.quit)

    def heartbeat() -> None:
        job = jobs[0]
        elapsed = int(time.monotonic() - state["started"])
        out("PROGRESS", f"{elapsed}s · {job.asset_id} status={job.status} progress≈{job.progress(time.time())}% · "
            f"bridge={bridge.state}")
        if elapsed > OVERALL_TIMEOUT_SEC:
            out("TIMEOUT", "quá thời gian kiểm thử, dừng gửi (video đang tạo vẫn có thể xong trên Flow)")
            runner.stop()
            QTimer.singleShot(2000, app.quit)

    bridge.state_changed.connect(on_bridge_state)
    runner.cooldown_changed.connect(on_cooldown)
    runner.running_changed.connect(on_running)
    timer = QTimer()
    timer.timeout.connect(heartbeat)
    timer.start(15000)

    runner.enqueue(jobs, settings, tool_url)
    if runner.running:
        app.exec()

    job = jobs[0]
    out("RESULT", f"status={job.status} error={job.error!r} path={job.path!r}")
    if state["login"]:
        out("RESULT", "LOGIN_REQUIRED: mở app → Login Google Flow để đăng nhập rồi chạy lại.")
    if state["cooldown"]:
        out("RESULT", f"FLOW_REJECTED: {state['cooldown']}")
    if job.status == JOB_DONE and job.path:
        data = Path(job.path).read_bytes()
        out("RESULT", f"file {job.path} {len(data)} bytes mp4={json.dumps(inspect_mp4(data), ensure_ascii=False)}")
        with csv_path.open(encoding="utf-8-sig", newline="") as handle:
            row = next(r for r in csv.DictReader(handle) if r.get("asset_id") == asset_id)
        out("RESULT", f"CSV provider={row.get('provider')!r} path={row.get('path')!r}")
        state["exit"] = 0
    out("RESULT", f"inflight={job_store.load_inflight(csv_path)} queue={job_store.load_queue(csv_path)} "
        f"lock_exists={job_store.lock_path(csv_path).exists()}")
    bridge.page.deleteLater()
    return state["exit"]


if __name__ == "__main__":
    raise SystemExit(main())
