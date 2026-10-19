"""Mở app youtube-suite đầy đủ (MainWindow thật, cùng các profile tài khoản Muse) rồi tự bắt đầu tạo video
Muse cho mọi dòng chưa có video của CSV. TỐN HẠN MỨC/TOKENS như bấm "Bắt đầu tạo" trên giao diện.

Dùng chế độ (Muse/Meta/cả hai) và số prompt/tin đã lưu trong app. Log của runner và bộ quản lý tài khoản
in ra stdout. Đóng cửa sổ app để kết thúc. Đóng app youtube-suite đang mở trước khi chạy (dùng chung profile).

    python dev_scripts/run_app_muse.py --csv "D:/.../script_beat.csv"
"""

from __future__ import annotations

import argparse
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QTimer  # noqa: E402
from PySide6.QtGui import QIcon  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from app.paths import app_icon_path  # noqa: E402
from app.settings_service import load_settings  # noqa: E402
from features.generation.domain.models import JOB_ERROR, JOB_PENDING  # noqa: E402
from infrastructure.proxy.proxy_service import apply_app_proxy  # noqa: E402


def out(tag: str, message: str) -> None:
    print(f"{datetime.now():%H:%M:%S} {tag:<7} {message}", flush=True)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--csv", required=True)
    args = parser.parse_args()

    settings = load_settings()
    apply_app_proxy(settings)
    app = QApplication(sys.argv)
    app.setWindowIcon(QIcon(str(app_icon_path())))

    from ui.main_window import MainWindow

    window = MainWindow(initial_settings=settings)
    window.showMaximized()
    page = window.muse_page
    for runner in (window.muse_runner, window.meta_runner):
        runner.log_message.connect(lambda level, text: out(level, text))
        runner.alert.connect(lambda level, text: out("ALERT", f"{level} {text}"))
        runner.running_changed.connect(lambda running, name=runner.spec.name: out("RUNNING", f"{name} {running}"))
    window.muse_accounts.log_message.connect(lambda level, text: out(level, text))

    def start() -> None:
        window._show_muse_page()
        page.load_csv(args.csv)
        jobs = [job for job in page.jobs if job.status in (JOB_PENDING, JOB_ERROR)]
        out("INFO", f"{len(page.jobs)} dòng, {len(jobs)} video chưa có · chế độ {window.chat_video.mode} · "
            f"{window.muse_runner.batch_size} prompt/tin")
        if jobs:
            window.chat_video.enqueue(jobs)

    # Chờ trang Muse kiểm tra đăng nhập lúc mở app.
    QTimer.singleShot(8000, start)
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
