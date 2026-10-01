"""Bootstrap khởi động ứng dụng."""

from __future__ import annotations

import sys

from PySide6.QtCore import QEvent, QObject, QTimer
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication, QWidget

from app.instance_guard import kill_previous_instance, record_current_instance, start_exit_watchdog
from app.paths import app_icon_path
from app.settings_service import AppSettings, load_settings
from infrastructure.proxy.proxy_service import apply_app_proxy


class _QuitWhenMainWindowCloses(QObject):
    """Thoát app khi MainWindow đóng, kể cả khi còn cửa sổ/popup khác đang mở."""

    def __init__(self, app: QApplication, window: QWidget) -> None:
        super().__init__(app)
        self._app = app
        self._window = window

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:
        if obj is self._window and event.type() == QEvent.Type.Close:
            # closeEvent có thể ignore (user chọn "Ở lại"), nên kiểm tra sau khi xử lý xong.
            QTimer.singleShot(0, self._quit_if_closed)
        return False

    def _quit_if_closed(self) -> None:
        if not self._window.isVisible():
            self._app.quit()


def run_app(
    initial_csv: str | None = None,
    initial_export_dir: str | None = None,
) -> int:
    """Khởi động QApplication và mở MainWindow."""
    kill_previous_instance()
    record_current_instance()

    settings: AppSettings = load_settings()
    apply_app_proxy(settings)

    app = QApplication(sys.argv)
    app.setWindowIcon(QIcon(str(app_icon_path())))
    # Kết nối trước MainWindow để watchdog chạy trước mọi slot dọn dẹp có thể bị treo.
    app.aboutToQuit.connect(start_exit_watchdog)

    from ui.main_window import MainWindow

    try:
        window = MainWindow(
            initial_csv=initial_csv,
            initial_export_dir=initial_export_dir,
            initial_settings=settings,
        )
        window.installEventFilter(_QuitWhenMainWindowCloses(app, window))
        window.showMaximized()
        return app.exec()
    finally:
        # Cả khi crash bằng exception: không để thread nền giữ process sống mãi.
        start_exit_watchdog()
