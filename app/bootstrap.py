"""Bootstrap khởi động ứng dụng."""

from __future__ import annotations

import atexit
import faulthandler
import sys
import time

from PySide6.QtCore import QEvent, QObject, QtMsgType, QTimer, qInstallMessageHandler
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication, QWidget

from app.diag_heartbeat import attach_gui_tick, start_heartbeat
from app.instance_guard import kill_previous_instance, record_current_instance, start_exit_watchdog
from app.paths import app_icon_path, user_data_dir
from app.settings_service import AppSettings, load_settings
from infrastructure.browser.identity import configure_chromium_proxy_privacy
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


_crash_file = None


def _install_crash_log() -> None:
    """App chạy bằng pythonw (không có console): ghi lỗi chết process (qFatal, segfault, abort)
    và cảnh báo nặng của Qt vào logs/crash/ để lần sau biết nguyên nhân. File rỗng thì xóa khi thoát bình thường."""
    global _crash_file
    try:
        folder = user_data_dir() / "logs" / "crash"
        folder.mkdir(parents=True, exist_ok=True)
        # Lần trước bị watchdog os._exit (bỏ qua atexit) thì còn file rỗng.
        for old in folder.glob("crash_*.log"):
            if old.stat().st_size == 0:
                old.unlink(missing_ok=True)
        path = folder / f"crash_{time.strftime('%Y%m%d_%H%M%S')}.log"
        _crash_file = open(path, "a", encoding="utf-8", buffering=1)  # noqa: SIM115
    except OSError:
        return
    faulthandler.enable(_crash_file, all_threads=True)
    if sys.stderr is None:
        # Traceback của exception trong slot Qt cũng vào file thay vì mất.
        sys.stderr = _crash_file

    def on_qt_message(kind, context, message) -> None:
        if kind in (QtMsgType.QtCriticalMsg, QtMsgType.QtFatalMsg):
            _crash_file.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} Qt {kind.name}: {message}\n")
            _crash_file.flush()

    qInstallMessageHandler(on_qt_message)

    def cleanup() -> None:
        try:
            faulthandler.disable()
            if sys.stderr is _crash_file:
                sys.stderr = None
            _crash_file.close()
            if path.stat().st_size == 0:
                path.unlink()
        except OSError:
            pass

    atexit.register(cleanup)


def run_app(
    initial_csv: str | None = None,
    initial_export_dir: str | None = None,
) -> int:
    """Khởi động QApplication và mở MainWindow."""
    _install_crash_log()
    start_heartbeat()
    kill_previous_instance()
    record_current_instance()

    settings: AppSettings = load_settings()
    # Chromium chỉ đọc policy WebRTC lúc khởi tạo; cấu hình trước
    # QApplication và trước khi MainWindow tạo bất kỳ QWebEngineProfile nào.
    configure_chromium_proxy_privacy(settings.proxy_socks5_enabled)
    apply_app_proxy(settings)

    app = QApplication(sys.argv)
    app.setWindowIcon(QIcon(str(app_icon_path())))
    attach_gui_tick(app)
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
