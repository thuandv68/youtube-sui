"""Kiểm tra "Xóa dữ liệu Flow (giữ đăng nhập)" trên profile Google Flow thật (KHÔNG tốn credit).

In tên cookie Flow sẽ xóa (không in giá trị), chạy SiteDataCleaner như nút trên app, rồi mở URL
tool để xác nhận vẫn đăng nhập (thấy YTS Bridge, không bị chuyển sang accounts.google.com).
Đóng app youtube-suite trước khi chạy.

    python dev_scripts/check_clear_flow_data.py
"""

from __future__ import annotations

import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QTimer  # noqa: E402
from PySide6.QtWebEngineWidgets import QWebEngineView  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from app.paths import google_flow_profile_dir  # noqa: E402
from app.settings_service import load_settings  # noqa: E402
from features.generation.project import job_store  # noqa: E402
from infrastructure.browser.controller import BrowserController  # noqa: E402
from infrastructure.browser.identity import apply_chrome_identity  # noqa: E402
from infrastructure.browser.site_data import SiteDataCleaner  # noqa: E402
from infrastructure.proxy.proxy_service import apply_app_proxy  # noqa: E402
from providers.google_flow.bridge_client import FlowBridgeClient  # noqa: E402
from providers.google_flow.site_data import FLOW_SITE_DOMAINS, FLOW_SITE_ORIGINS  # noqa: E402


def out(tag: str, message: str) -> None:
    print(f"{datetime.now():%H:%M:%S} {tag:<6} {message}", flush=True)


def main() -> int:
    settings = load_settings()
    apply_app_proxy(settings)
    app = QApplication(sys.argv)
    view = QWebEngineView()
    browser = BrowserController(view, google_flow_profile_dir(), profile_name="FootageFinderGoogleFlowProfile")
    browser.apply_settings(settings)
    apply_chrome_identity(browser.profile)
    result = {"exit": 1}
    # Tạo ngay sau profile, trước khi tải trang: còn đọc được file Cookies.
    cleaner = SiteDataCleaner(browser.profile, FLOW_SITE_DOMAINS, FLOW_SITE_ORIGINS)
    out("COOKIE", f"cookie Flow sẽ xóa: {cleaner.cookie_names}")

    def check_login(summary: str) -> None:
        out("CLEAR", summary)
        bridge = FlowBridgeClient(browser.profile, app)  # parent giữ bridge sống sau khi hàm này trả về
        bridge.diag.connect(lambda text: out("DIAG", text[:160]))
        bridge.page.urlChanged.connect(lambda url: out("URL", url.toString()[:120]))
        _, tool_url = job_store.load_generation_settings()

        def on_ready(ok: bool, message: str) -> None:
            out("LOGIN", f"ok={ok} state={bridge.state} url={bridge.page.url().toString()[:90]} message={message}")
            result["exit"] = 0 if ok else 1
            # Chờ Chromium ghi thay đổi cookie xuống đĩa trước khi thoát.
            QTimer.singleShot(3000, app.quit)

        bridge.ensure_ready(tool_url, on_ready)

    cleaner.clear(check_login)
    QTimer.singleShot(120_000, app.quit)
    app.exec()
    return result["exit"]


if __name__ == "__main__":
    raise SystemExit(main())
