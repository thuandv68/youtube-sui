"""Bootstrap khởi động ứng dụng."""

from __future__ import annotations

import sys

from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication

from app.paths import app_icon_path
from app.settings_service import AppSettings, load_settings
from infrastructure.proxy.proxy_service import apply_app_proxy


def run_app(
    initial_csv: str | None = None,
    initial_export_dir: str | None = None,
) -> int:
    """Khởi động QApplication và mở MainWindow."""
    settings: AppSettings = load_settings()
    apply_app_proxy(settings)

    app = QApplication(sys.argv)
    app.setWindowIcon(QIcon(str(app_icon_path())))

    from ui.main_window import MainWindow

    window = MainWindow(
        initial_csv=initial_csv,
        initial_export_dir=initial_export_dir,
        initial_settings=settings,
    )
    window.showMaximized()
    return app.exec()
