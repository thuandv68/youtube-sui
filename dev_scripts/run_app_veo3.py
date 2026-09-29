"""Mở app youtube-suite đầy đủ (MainWindow thật, cùng profile đăng nhập Google Flow) rồi tự bắt đầu
tạo video VEO3 từ dòng veo3 thứ N của CSV. TỐN CREDIT như bấm "Bắt đầu tạo" trên giao diện.

Dùng khi cần chạy thật mà không bấm tay: nạp CSV vào trang "Tạo video VEO3", lấy các dòng còn
Chờ tính từ dòng veo3 thứ N (1 = dòng veo3 đầu tiên của CSV), dùng cấu hình video đã lưu trong app.
Log trên Nhật ký của app được in ra stdout để theo dõi. Đóng cửa sổ app để kết thúc.
Đóng app youtube-suite đang mở trước khi chạy (dùng chung profile).

    python dev_scripts/run_app_veo3.py --csv "D:/.../script.csv" --from-row 50
    # xóa dữ liệu Flow (giữ đăng nhập) như nút "Xóa dữ liệu Flow" rồi mới bắt đầu:
    python dev_scripts/run_app_veo3.py --csv "D:/.../script.csv" --from-row 100 --clear-flow-data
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
from features.generation.domain.models import JOB_PENDING, estimate_credits  # noqa: E402
from infrastructure.proxy.proxy_service import apply_app_proxy  # noqa: E402


def out(tag: str, message: str) -> None:
    print(f"{datetime.now():%H:%M:%S} {tag:<7} {message}", flush=True)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--csv", required=True)
    parser.add_argument("--from-row", type=int, default=1, help="dòng veo3 thứ mấy (tính từ 1)")
    parser.add_argument("--clear-flow-data", action="store_true", help="xóa dữ liệu Flow (giữ đăng nhập) trước khi chạy")
    args = parser.parse_args()

    settings = load_settings()
    apply_app_proxy(settings)
    app = QApplication(sys.argv)
    app.setWindowIcon(QIcon(str(app_icon_path())))

    from ui.main_window import MainWindow

    window = MainWindow(initial_settings=settings)
    window.showMaximized()
    page = window.video_page
    runner = window.video_runner
    runner.log_message.connect(lambda level, text: out(level, text))
    runner.alert.connect(lambda level, text: out("ALERT", f"{level} {text}"))
    runner.cooldown_changed.connect(lambda cooling, reason: out("COOLDOWN", f"{cooling} {reason}"))
    runner.running_changed.connect(lambda running: out("RUNNING", str(running)))
    window.flow_bridge.state_changed.connect(lambda state, text: out("BRIDGE", f"{state}: {text}"))

    def start() -> None:
        window._show_video_page()
        page.load_csv(args.csv)
        if not page.jobs:
            out("RESULT", "CSV không có dòng veo3")
            return
        start_index = max(args.from_row, 1) - 1
        jobs = [job for job in page.jobs[start_index:] if job.status == JOB_PENDING]
        first = page.jobs[start_index] if start_index < len(page.jobs) else None
        out("INFO", f"dòng veo3 thứ {args.from_row} = {first.asset_id if first else '?'}; "
            f"{len(jobs)} video còn Chờ từ đó · {page.settings.model} {page.settings.duration}s · "
            f"ước tính {estimate_credits(len(jobs), page.settings)} credit")
        if jobs:
            runner.enqueue(jobs, page.settings, page.tool_url)

    def clear_then_start() -> None:
        # Như bấm nút "Xóa dữ liệu Flow" (bỏ hộp xác nhận vì người chạy script đã chọn cờ này).
        out("INFO", "xóa dữ liệu Flow (giữ đăng nhập Google)...")
        window.google_flow_data_cleaner.clear(lambda summary: (out("CLEAR", summary), start()))

    # Chờ extension đi kèm nạp xong và kết nối để lời gọi đầu tiên đã có thể đi qua extension.
    QTimer.singleShot(4000, clear_then_start if args.clear_flow_data else start)
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
