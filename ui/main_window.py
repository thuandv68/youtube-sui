"""Main window của Youtube Suite AI."""

from __future__ import annotations

import json
import sys
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QEasingCurve, QPropertyAnimation, QSize, Qt, QTimer
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWebEngineCore import QWebEngineProfile
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QStackedWidget,
    QCheckBox,
    QSplitter,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from app.constants import APP_AUTHOR, APP_COPYRIGHT, APP_COPYRIGHT_YEAR, APP_NAME, APP_VERSION, PROXY_CHECK_URL
from app.paths import (
    app_icon_path,
    browser_profile_dir,
    google_flow_profile_dir,
    globe_icon_path,
    meta_profile_dir,
    muse_profile_dir,
    user_data_dir,
)
from app.live_control import LiveControl
from app.run_logger import RunLogger
from app.settings_service import AppSettings, load_settings, save_settings
from features.footage.project.csv_loader import CsvLoadError, load_search_input_csv
from features.footage.project.csv_progress import apply_existing_asset_status
from features.footage.application.search_runner import DOWNLOADED_TO_ROW_STATUS, JobRunner
from features.footage.domain.models import (
    CANDIDATE_DOWNLOADED,
    CANDIDATE_DOWNLOADING,
    CANDIDATE_DOWNLOAD_ERROR,
    CANDIDATE_DOWNLOAD_STOPPED,
    CANDIDATE_REUSED,
    StockCandidate,
    ROW_AI_ERROR,
    ROW_ASSET_DOWNLOADED,
    ROW_ASSET_PREFILLED,
    ROW_ASSET_REUSED,
    ROW_ERROR,
    ROW_FOUND,
    ROW_NO_RESULT,
    ROW_PENDING,
    ROW_SCORING,
    ROW_SEARCHING,
    ROW_SKIPPED,
    SearchInputRow,
)
from features.footage.project.recovery_service import clear_recovery, load_recovery, save_recovery
from features.footage.domain.source_provider import DEFAULT_SOURCE_PROVIDER, normalize_source_provider
from features.footage.application.download_runner import DownloadRunner
from features.footage.application.envato_session import EnvatoSessionManager
from features.footage.ui.envato_session_panel import EnvatoSessionPanel
from providers.stock.envato.session_store import EnvatoSessionStore
from infrastructure.browser.controller import BrowserController
from infrastructure.browser.identity import apply_chrome_identity
from providers.stock.envato.constants import ENVATO_HOME_URL
from providers.stock.envato.login_check_script import CHECK_LOGIN_SCRIPT
from infrastructure.proxy.proxy_service import proxy_signature, proxy_summary
from providers.google_flow.extension_websocket_service import FlowExtensionWebSocketService
from ui.pages.settings_page import SettingsPage
from features.footage.ui.queue_table import QueueTableController
from ui.theme import APP_STYLE_SHEET, SECTION_TITLE_STYLE
from ui.widgets.csv_dialog import choose_csv_file
from ui.widgets.follow_scroll import follow_scroll_widget
from features.footage.ui.footage_card import FootageCard
from features.generation.application.switchable_backend import SwitchableVideoBackend
from features.generation.application.google_flow_video_backend import GoogleFlowVideoBackend
from features.generation.application.video_runner import VideoRunner
from features.generation.testing.mock_backend import MockVideoBackend
from features.generation.ui.video_page import VideoGenerationPage
from dataclasses import replace as dc_replace

from features.generation.application.chat_video_dispatcher import MUSE_LANES, ChatVideoDispatcher, shared_lock_owner
from features.generation.application.chat_video_spec import META_SPEC, MUSE_SPEC
from features.generation.application.meta_accounts import MetaAccountManager
from features.generation.application.muse_accounts import MuseAccountManager
from features.generation.application.muse_runner import MuseRunner
from features.generation.ui.meta_accounts_panel import MetaAccountsPanel
from features.generation.ui.muse_accounts_panel import MuseAccountsPanel
from features.generation.ui.muse_page import MuseVideoPage
from ui.widgets.lane_tabs import LaneTabs
from providers.meta_ai import dom_scripts as meta_dom_scripts
from providers.meta_ai.account_store import MetaAccountStore
from providers.meta_ai.meta_client import META_HOME_URL, MetaClient
from providers.muse import dom_scripts as muse_dom_scripts
from providers.muse.account_store import MuseAccountStore
from providers.muse.muse_client import MUSE_ERROR, MUSE_HOME_URL, MUSE_NOT_LOGGED_IN, MUSE_READY, MuseClient
from providers.google_flow.video_workflow import GoogleFlowVideoWorkflow


LOGIN_NOT_CHECKED = "not_checked"
# Tab tạm tắt vì chưa chạy thật được: nút sidebar mờ, không mở được trang (kể cả từ nút ở trang khác).
DISABLED_PAGES = {"video", "google_flow", "meta_login"}
DISABLED_PAGE_TIP = "Tạm tắt: chức năng này chưa chạy thật được"

LOGIN_CHECKING = "checking"
LOGIN_LOGGED_IN = "logged_in"
LOGIN_NOT_LOGGED_IN = "not_logged_in"

GOOGLE_FLOW_HOME_URL = "https://flow.google.com/"
GOOGLE_FLOW_CHECK_LOGIN_SCRIPT = r"""
(() => {
  const clean = (value) => (value || "").replace(/\s+/g, " ").trim();
  const url = window.location.href;
  const host = window.location.hostname;
  const text = clean(document.body?.innerText || "").toLowerCase();

  const loginSignals = [
    "sign in",
    "email or phone",
    "use your google account",
    "create account",
    "forgot email",
    "password"
  ];

  const appSignals = [
    "textarea",
    "[contenteditable='true']",
    "button[aria-label*='Create']",
    "a[href*='project']",
    "a[href*='library']"
  ];

  const hasAppSignal = appSignals.some((selector) => Boolean(document.querySelector(selector)));
  const onFlow = /(^|\.)flow\.google\.com$/i.test(host);
  const onGoogleAuth = /accounts\.google\.com|signin|oauth|ServiceLogin/i.test(url);
  const hasLoginText = loginSignals.some((signal) => text.includes(signal));
  const loggedIn = onFlow && !onGoogleAuth && !hasLoginText;
  const notLoggedIn = onGoogleAuth || (hasLoginText && !hasAppSignal);

  return JSON.stringify({
    logged_in: loggedIn,
    not_logged_in: notLoggedIn,
    url,
    debug: {
      host,
      has_app_signal: hasAppSignal,
      has_login_text: hasLoginText,
      on_flow: onFlow,
      on_google_auth: onGoogleAuth,
      ready_state: document.readyState
    }
  });
})();
"""

SHOW_TEMP_IMPORT_DB_BUTTON = False
# Menu tạm ẩn (trang vẫn tồn tại, vẫn mở được bằng code/ctl.py show): Tạo video VEO3, Đăng nhập Google Flow, Đăng nhập Meta AI.
SHOW_VEO3_MENU = False
SHOW_GOOGLE_FLOW_MENU = False
SHOW_META_LOGIN_MENU = False

SEARCH_PROGRESS_DONE_STATUSES = {
    ROW_FOUND,
    ROW_NO_RESULT,
    ROW_ERROR,
    ROW_AI_ERROR,
    ROW_SKIPPED,
    ROW_ASSET_PREFILLED,
    ROW_ASSET_DOWNLOADED,
    ROW_ASSET_REUSED,
}


class MainWindow(QMainWindow):
    """Cửa sổ chính: ưu tiên queue, browser Envato, result grid và log."""

    def __init__(
        self,
        initial_csv: str | None = None,
        initial_export_dir: str | None = None,
        initial_settings: AppSettings | None = None,
    ) -> None:
        super().__init__()
        self.rows: list[SearchInputRow] = []
        self.selected_candidates: list[StockCandidate] = []
        self.csv_path: Path | None = None
        self.download_output_dir = (
            Path(initial_export_dir).resolve()
            if initial_export_dir
            else None
        )
        self.displayed_source_rows: set[str] = set()
        self.displayed_cards: list[FootageCard] = []
        self.card_by_candidate_id: dict[str, FootageCard] = {}
        self.card_by_source_row_id: dict[str, FootageCard] = {}
        self.download_selected_candidate_ids: set[str] = set()
        self.candidate_pools_by_row_id: dict[str, list[StockCandidate]] = {}
        self.rejected_candidate_ids_by_row_id: dict[str, set[str]] = {}
        self.codex_session_id: str = ""
        self.queue = QueueTableController()
        self.settings: AppSettings = initial_settings or load_settings()
        self.run_logger = RunLogger()
        # Log phiên + status.json + HTTP điều khiển (127.0.0.1): giám sát/điều khiển được cả khi người dùng tự mở app.
        self.live = LiveControl(self)
        self.login_state = LOGIN_NOT_CHECKED
        self.google_flow_login_state = LOGIN_NOT_CHECKED
        self.muse_login_state = LOGIN_NOT_CHECKED
        self.meta_login_state = LOGIN_NOT_CHECKED
        self._pending_login_check_after_load = False
        self._pending_google_flow_login_check_after_load = False
        self._auto_download_waiting_candidate_id = ""
        # Import DB là tính năng phụ (đang tạm ẩn qua SHOW_TEMP_IMPORT_DB_BUTTON),
        # dev_scripts chỉ được import lazy khi user thật sự bấm nút.
        self.asset_importer: object | None = None
        self._grid_relayout_suspended = False
        self._grid_relayout_pending = False
        self._lazy_thumbnail_timer = QTimer(self)
        self._lazy_thumbnail_timer.setSingleShot(True)
        self._lazy_thumbnail_timer.setInterval(80)
        self._lazy_thumbnail_timer.timeout.connect(self._load_visible_card_thumbnails)

        self.setWindowTitle(f"{APP_NAME} v{APP_VERSION}")
        self.setWindowIcon(QIcon(str(app_icon_path())))
        self.resize(1440, 900)
        self.setStyleSheet(APP_STYLE_SHEET)

        self.browser_view = QWebEngineView()
        self.browser = BrowserController(self.browser_view, browser_profile_dir())
        # Cookie Envato export từ Chrome: browser nhúng khai báo giống Chrome (như Muse/Meta/Flow) cho phiên khớp hơn.
        apply_chrome_identity(self.browser.profile)
        self.google_flow_browser_view = QWebEngineView()
        self.google_flow_browser = BrowserController(
            self.google_flow_browser_view,
            google_flow_profile_dir(),
            profile_name="FootageFinderGoogleFlowProfile",
        )
        apply_chrome_identity(self.google_flow_browser.profile)
        self.google_flow_extension_ws = FlowExtensionWebSocketService(self)
        self.google_flow_video_backend = GoogleFlowVideoBackend(
            GoogleFlowVideoWorkflow(), self.google_flow_extension_ws, self
        )
        self.video_backend = SwitchableVideoBackend(
            self.google_flow_video_backend,
            mock_factory=MockVideoBackend,
            parent=self,
        )
        self.video_runner = VideoRunner(self.video_backend, self)
        self.video_backend.jobs_lost.connect(self.video_runner.on_backend_reset)
        # Muse: tab đăng nhập là browser nhúng; tạo video chạy trên trang ẩn cùng profile, điều khiển qua DOM.
        # Mỗi tài khoản Muse một profile; đọc danh sách trước khi mở browser để kịp xóa profile tài khoản đã xóa.
        self.muse_accounts_store = MuseAccountStore(user_data_dir())
        self.muse_browser_view = QWebEngineView()
        self.muse_browser = BrowserController(self.muse_browser_view, muse_profile_dir(), profile_name="FootageFinderMuseProfile")
        self.muse_browser.set_zoom_factor(1.0)  # Tab đăng nhập Muse hiển thị 100%, không theo zoom Envato.
        apply_chrome_identity(self.muse_browser.profile)
        self.muse_client = MuseClient(self.muse_browser.profile, self)
        # Muse và Meta AI dùng chung hàng đợi + khóa CSV để chạy song song trên cùng một CSV.
        self.chat_video_queue: list = []
        chat_lock_owner = shared_lock_owner()
        self.muse_runner = MuseRunner(self.muse_client, self, queue=self.chat_video_queue, lock_owner=chat_lock_owner)
        self.muse_accounts = MuseAccountManager(self.muse_accounts_store, self.muse_browser, self.muse_client, self)
        self.muse_accounts.activate_current()
        self.muse_accounts.log_message.connect(self._append_log)
        self.muse_accounts.accounts_changed.connect(self._on_muse_accounts_changed)
        self.muse_runner.account_gate = self.muse_accounts.gate
        self.muse_runner.on_unavailable = self.muse_accounts.report_unavailable
        self.muse_runner.on_video_limit = self.muse_accounts.report_video_limit
        self.muse_runner.on_region_blocked = self.muse_accounts.report_region_blocked
        self.muse_runner.video_saved.connect(self.muse_accounts.count_video)
        # Dừng tạo (xong hoặc bấm Dừng): đọc lại token để bảng tài khoản có số sau batch cuối.
        self.muse_runner.running_changed.connect(
            lambda running: None if running else QTimer.singleShot(
                3000, lambda: None if self.muse_runner.running else self.muse_accounts.refresh_after_run()
            )
        )
        self.muse_browser.load_finished.connect(self._maybe_check_muse_login_after_load)
        self._pending_muse_login_check_after_load = False
        # Luồng Muse 2 và 3 (chế độ Muse ×2/×3): mỗi luồng một trang điều khiển + tab trình duyệt riêng, tài khoản
        # riêng (lane2_id/lane3_id), chung danh sách tài khoản/profile với luồng 1. Profile tạo sẵn của controller chỉ
        # là chỗ giữ, đổi ngay sang profile tài khoản khi luồng nhận tài khoản.
        self.muse2_browser_view, self.muse2_browser, self.muse2_client, self.muse2_runner, self.muse2_accounts = (
            self._build_muse_lane(2, chat_lock_owner)
        )
        self.muse3_browser_view, self.muse3_browser, self.muse3_client, self.muse3_runner, self.muse3_accounts = (
            self._build_muse_lane(3, chat_lock_owner)
        )
        # Các luồng Muse theo thứ tự: (browser, client, accounts, runner).
        self.muse_lanes = [
            (self.muse_browser, self.muse_client, self.muse_accounts, self.muse_runner),
            (self.muse2_browser, self.muse2_client, self.muse2_accounts, self.muse2_runner),
            (self.muse3_browser, self.muse3_client, self.muse3_accounts, self.muse3_runner),
        ]
        lane_managers = [lane[2] for lane in self.muse_lanes]
        for index, manager in enumerate(lane_managers, start=1):
            manager.peers = [m for m in lane_managers if m is not manager]
            # Luồng i tham gia khi chế độ đang chọn chạy ít nhất i luồng Muse.
            manager.in_use = lambda i=index: getattr(self, "chat_video", None) is not None and MUSE_LANES.get(self.chat_video.mode, 0) >= i
        for manager in lane_managers[1:]:
            manager.assign_idle()
            manager.activate_current()
        # Nối log sau khi nhận tài khoản ban đầu (khung Nhật ký chưa dựng).
        for manager in lane_managers[1:]:
            manager.log_message.connect(self._append_log)
            manager.accounts_changed.connect(self._on_muse_accounts_changed)
        # Meta AI: cùng cách làm với Muse (tab đăng nhập nhúng, trang ẩn điều khiển DOM, mỗi tài khoản một profile).
        self.meta_accounts_store = MetaAccountStore(user_data_dir())
        self.meta_browser_view = QWebEngineView()
        self.meta_browser = BrowserController(self.meta_browser_view, meta_profile_dir(), profile_name="FootageFinderMetaProfile")
        self.meta_browser.set_zoom_factor(1.0)
        apply_chrome_identity(self.meta_browser.profile)
        self.meta_client = MetaClient(self.meta_browser.profile, self)
        self.meta_runner = MuseRunner(
            self.meta_client, self, spec=META_SPEC, queue=self.chat_video_queue,
            lock_owner=chat_lock_owner, logger=self.muse_runner.logger,
        )
        self.meta_accounts = MetaAccountManager(self.meta_accounts_store, self.meta_browser, self.meta_client, self)
        self.meta_accounts.activate_current()
        self.meta_accounts.log_message.connect(self._append_log)
        self.meta_accounts.accounts_changed.connect(self._on_meta_accounts_changed)
        self.meta_runner.account_gate = self.meta_accounts.gate
        self.meta_runner.on_quota = self.meta_accounts.report_quota
        self.meta_runner.video_saved.connect(self.meta_accounts.count_video)
        self.meta_browser.load_finished.connect(self._maybe_check_meta_login_after_load)
        self._pending_meta_login_check_after_load = False
        self.chat_video = ChatVideoDispatcher(
            self.muse_runner, self.meta_runner, self.chat_video_queue, self, muse2=self.muse2_runner, muse3=self.muse3_runner,
        )
        self.runner = JobRunner(self.browser)
        self.downloader = DownloadRunner(self.browser)
        self._apply_settings(self.settings, announce=False)
        self._connect_runner()
        self._connect_downloader()
        self.browser.load_finished.connect(self._maybe_check_login_after_load)
        # Envato: một tài khoản, đăng nhập bằng file cookie .txt (vẫn đăng nhập tay trong browser được).
        self.envato_session = EnvatoSessionManager(EnvatoSessionStore(user_data_dir()), self.browser, self)
        self.envato_session.is_busy = lambda: self.runner.running or self.downloader.running
        self.envato_session.log_message.connect(self._append_log)
        self.envato_session.cookies_imported.connect(self._on_envato_cookies_imported)
        self.google_flow_browser.load_finished.connect(self._maybe_check_google_flow_login_after_load)

        self._build_ui()
        # Không cài Python event filter ở cấp QApplication. Trên macOS, filter
        # toàn cục nhận cả event từ các QQuickItem nội bộ của QtWebEngine và có
        # thể làm PySide truy cập QObject đã bị huỷ (EXC_BAD_ACCESS). Các nút
        # hiện có chỉ cần con trỏ được đặt trực tiếp.
        for button in self.findChildren(QPushButton):
            button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.chat_video.alert.connect(lambda level, text: self.live.log.write("ALERT", f"{level} {text}"))
        self.live.start()
        self.google_flow_extension_ws.listening_changed.connect(self._on_google_flow_ws_listening_changed)
        self.google_flow_extension_ws.client_connection_changed.connect(self._on_google_flow_ws_client_changed)
        self.google_flow_extension_ws.ping_finished.connect(self._on_google_flow_ws_ping_finished)
        self.google_flow_extension_ws.start()
        app = QApplication.instance()
        if app is not None:
            app.aboutToQuit.connect(self.google_flow_extension_ws.stop)
            app.aboutToQuit.connect(self.live.stop)
            app.aboutToQuit.connect(self.google_flow_video_backend.shutdown)
        self._append_log("INFO", f"Proxy phiên hiện tại: {proxy_summary(self.settings)}.")
        self._set_login_state(LOGIN_NOT_CHECKED)
        self._set_google_flow_login_state(LOGIN_NOT_CHECKED)
        # Nạp file cookie mới trước khi mở Envato; trên macOS vẫn trì hoãn
        # việc khởi động renderer cho tới khi user mở đúng trang Envato.
        self.envato_session.reload_if_changed_on_start()
        # QtWebEngine trên macOS không ổn định nếu trang renderer nặng được tải trong
        # QStackedWidget còn đang ẩn. Chỉ tải Envato sau khi user mở đúng trang đó.
        if sys.platform != "darwin":
            self._pending_login_check_after_load = True
            self._set_login_state(LOGIN_CHECKING)
            self.browser.load_url(ENVATO_HOME_URL)
        # Mở sẵn trang Đăng nhập Muse và kiểm tra đăng nhập ngay khi mở app (như Envato). Tab đăng nhập đang ẩn thì
        # Muse không hydrate (STATE_JS không kết luận được), nên kiểm tra qua trang điều khiển ngoài màn hình.
        self.muse_browser.load_url(MUSE_HOME_URL)
        self.muse_client.state_changed.connect(self._on_muse_client_state)
        self._set_muse_login_state(LOGIN_CHECKING)
        self.muse_client.ensure_ready(lambda ok, message: None)
        # Luồng Muse 2/3 giống luồng 1: mở sẵn tab trình duyệt và kiểm tra đăng nhập ngay khi mở app.
        for browser, client, accounts, _runner in self.muse_lanes[1:]:
            if accounts.current() is not None:
                browser.load_url(MUSE_HOME_URL)
                client.ensure_ready(lambda ok, message: None)
        if initial_csv:
            csv_path = str(Path(initial_csv).resolve())
            self.csv_path_edit.setText(csv_path)
            QTimer.singleShot(0, lambda: self._load_csv(csv_path))

    def _build_muse_lane(self, index: int, lock_owner: str):
        """Luồng Muse thứ `index` (2, 3): trình duyệt + trang điều khiển + runner + manager tài khoản riêng."""
        name = f"Muse {index}"
        view = QWebEngineView()
        blank = user_data_dir() / f"muse_lane{index}_blank"
        blank.mkdir(parents=True, exist_ok=True)
        browser = BrowserController(view, blank, profile_name=f"FootageFinderMuseLane{index}")
        browser.set_zoom_factor(1.0)
        apply_chrome_identity(browser.profile)
        client = MuseClient(browser.profile, self)
        client.NAME = name
        runner = MuseRunner(
            client, self, spec=dc_replace(MUSE_SPEC, name=name), queue=self.chat_video_queue,
            lock_owner=lock_owner, logger=self.muse_runner.logger,
        )
        accounts = MuseAccountManager(
            self.muse_accounts_store, browser, client, self,
            slot=f"lane{index}_id", lane_name=name, lane_index=index, share_with=self.muse_accounts,
        )
        runner.account_gate = accounts.gate
        runner.on_unavailable = accounts.report_unavailable
        runner.on_video_limit = accounts.report_video_limit
        runner.on_region_blocked = accounts.report_region_blocked
        runner.video_saved.connect(accounts.count_video)
        runner.running_changed.connect(
            lambda running: None if running else QTimer.singleShot(
                3000, lambda: None if runner.running else accounts.refresh_after_run()
            )
        )
        return view, browser, client, runner, accounts

    def _build_ui(self) -> None:
        root = QWidget()
        root_layout = QVBoxLayout(root)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)
        self.setCentralWidget(root)

        content = QWidget()
        content_layout = QHBoxLayout(content)
        content_layout.setContentsMargins(0, 0, 0, 0)
        content_layout.setSpacing(0)
        content_layout.addWidget(self._build_sidebar())

        self.page_stack = QStackedWidget()
        self.page_stack.addWidget(self._build_search_page())
        self.page_stack.addWidget(self._build_envato_page())
        self.page_stack.addWidget(self._build_google_flow_page())
        self.page_stack.addWidget(self._build_settings_page())
        self.page_stack.addWidget(self._build_guide_page())
        self.video_page = VideoGenerationPage(self.video_runner, self.video_backend)
        self.video_page.log_message.connect(self._append_log)
        self.video_page.logs_toggle_requested.connect(lambda: self._toggle_logs_drawer())
        # Chưa đăng nhập Flow: người dùng đăng nhập trong browser của app (cùng profile với tool).
        self.video_page.open_flow_requested.connect(lambda: self._show_google_flow_page(True, True))
        self.page_stack.addWidget(self.video_page)
        self.muse_page = MuseVideoPage(
            self.chat_video, self.muse_client, self.meta_client, client2=self.muse2_client, client3=self.muse3_client,
        )
        self.muse_page.log_message.connect(self._append_log)
        self.muse_page.logs_toggle_requested.connect(lambda: self._toggle_logs_drawer())
        self.muse_page.open_login_requested.connect(lambda: self._show_muse_login_page(True, True))
        self.muse_page.open_meta_login_requested.connect(lambda: self._show_meta_login_page(True, True))
        # Mọi tài khoản hết lượt, tool đang chờ: hiện thông báo trên trang tạo video (không thì trông như đang chạy).
        for lane_index, lane in enumerate(self.muse_lanes, start=1):
            manager = lane[2]
            manager.wait_changed.connect(
                lambda until, account, name=f"Muse {lane_index}": self.muse_page.set_account_wait(name, until, account)
            )
        self.page_stack.addWidget(self.muse_page)
        self.muse_login_page = self._build_muse_login_page()
        self.page_stack.addWidget(self.muse_login_page)
        self.meta_login_page = self._build_meta_login_page()
        self.page_stack.addWidget(self.meta_login_page)
        self._on_muse_accounts_changed()
        self._on_meta_accounts_changed()
        content_layout.addWidget(self.page_stack, 1)
        content_layout.addWidget(self._build_log_drawer())
        root_layout.addWidget(content, 1)

        self._logs_open = False
        self._show_search_page()


    def _show_search_page(self, checked: bool = False) -> None:
        if hasattr(self, "page_stack"):
            self.page_stack.setCurrentIndex(0)
        self._sync_sidebar_selection("search")

    def _show_video_page(self, checked: bool = False) -> None:
        if "video" in DISABLED_PAGES:
            return
        if hasattr(self, "page_stack"):
            self.page_stack.setCurrentWidget(self.video_page)
        self._sync_sidebar_selection("video")

    def _show_muse_page(self, checked: bool = False) -> None:
        if hasattr(self, "page_stack"):
            self.page_stack.setCurrentWidget(self.muse_page)
        self._sync_sidebar_selection("muse")

    def _show_muse_login_page(self, checked: bool = False, load_home: bool = True) -> None:
        if hasattr(self, "page_stack"):
            self.page_stack.setCurrentWidget(self.muse_login_page)
        self._sync_sidebar_selection("muse_login")
        if load_home and "muse.ai" not in self.muse_browser.current_url():
            self._open_muse_home()

    def _show_meta_login_page(self, checked: bool = False, load_home: bool = True) -> None:
        if "meta_login" in DISABLED_PAGES:
            return
        if hasattr(self, "page_stack"):
            self.page_stack.setCurrentWidget(self.meta_login_page)
        self._sync_sidebar_selection("meta_login")
        if load_home and "meta.ai" not in self.meta_browser.current_url():
            self._open_meta_home()

    def _show_envato_page(self, checked: bool = False, load_home: bool = True) -> None:
        if hasattr(self, "page_stack"):
            self.page_stack.setCurrentIndex(1)
        self._sync_sidebar_selection("envato")
        if hasattr(self, "envato_page_btn"):
            self.envato_page_btn.setChecked(True)
        if load_home and "envato.com" not in self.browser.current_url():
            self._pending_login_check_after_load = True
            self._set_login_state(LOGIN_CHECKING)
            # Đợi native WebView được gắn/hiện xong sau setCurrentIndex rồi mới
            # khởi động renderer. Gọi load() trong cùng callback làm macOS crash.
            QTimer.singleShot(250, self._load_envato_home_if_needed)

    def _load_envato_home_if_needed(self) -> None:
        if "envato.com" not in self.browser.current_url():
            self.browser.load_url(ENVATO_HOME_URL)

    def _show_google_flow_page(self, checked: bool = False, load_home: bool = True) -> None:
        if "google_flow" in DISABLED_PAGES:
            return
        if hasattr(self, "page_stack"):
            self.page_stack.setCurrentIndex(2)
        self._sync_sidebar_selection("google_flow")
        if hasattr(self, "google_flow_page_btn"):
            self.google_flow_page_btn.setChecked(True)
        if load_home and "flow.google.com" not in self.google_flow_browser.current_url():
            self._open_google_flow_home()

    def _open_settings_from_sidebar(self, checked: bool = False) -> None:
        if hasattr(self, "page_stack"):
            self.page_stack.setCurrentIndex(3)
        if hasattr(self, "settings_panel"):
            self.settings_panel.load_settings(self.settings)
        self._sync_sidebar_selection("settings")

    def _open_guide_from_sidebar(self, checked: bool = False) -> None:
        if hasattr(self, "page_stack"):
            self.page_stack.setCurrentIndex(4)
        self._sync_sidebar_selection("guide")

    def _sync_sidebar_selection(self, active: str) -> None:
        buttons = {
            "search": getattr(self, "search_page_btn", None),
            "video": getattr(self, "video_page_btn", None),
            "muse": getattr(self, "muse_page_btn", None),
            "muse_login": getattr(self, "muse_login_page_btn", None),
            "meta_login": getattr(self, "meta_login_page_btn", None),
            "envato": getattr(self, "envato_page_btn", None),
            "google_flow": getattr(self, "google_flow_page_btn", None),
            "settings": getattr(self, "settings_page_btn", None),
            "guide": getattr(self, "guide_page_btn", None),
        }
        for key, button in buttons.items():
            if button is None:
                continue
            if key in DISABLED_PAGES:
                button.setEnabled(False)
                button.setToolTip(DISABLED_PAGE_TIP)
                dot = getattr(self, {"google_flow": "google_flow_status_dot", "meta_login": "meta_status_dot"}.get(key, ""), None)
                if dot is not None:
                    dot.hide()
            is_active = key == active
            button.setChecked(is_active)
            button.setStyleSheet(self._sidebar_button_style(is_active))
            button.style().unpolish(button)
            button.style().polish(button)
            button.update()

    def _build_sidebar(self) -> QWidget:
        wrapper = QFrame()
        wrapper.setObjectName("SidePanel")
        wrapper.setFixedWidth(210)
        wrapper.setStyleSheet("""
            QFrame#SidePanel {
                background:#080d16;
                border-right:1px solid #172133;
            }
            QPushButton#SidebarButton {
                background:transparent;
                border:0;
                border-radius:7px;
                color:#c7d2e3;
                padding:10px 12px;
                text-align:left;
                font-weight:700;
            }
            QPushButton#SidebarButton:hover {
                background:#101827;
                color:#ffffff;
            }
            QPushButton#SidebarButton:checked {
                background:#20173f;
                color:#ffffff;
                border:1px solid #5f42c9;
            }
        """)
        layout = QVBoxLayout(wrapper)
        layout.setContentsMargins(12, 14, 12, 12)
        layout.setSpacing(8)

        brand = QWidget()
        brand.setStyleSheet("background:transparent;")
        brand_layout = QHBoxLayout(brand)
        brand_layout.setContentsMargins(0, 0, 0, 14)
        brand_layout.setSpacing(8)
        logo = QLabel()
        logo.setFixedSize(28, 28)
        pixmap = QPixmap(str(app_icon_path()))
        if not pixmap.isNull():
            logo.setPixmap(pixmap.scaled(28, 28, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))
        brand_layout.addWidget(logo)
        # Tên app một dòng, phiên bản xuống dòng dưới để sidebar 210px không cắt tên.
        brand_text = QVBoxLayout()
        brand_text.setContentsMargins(0, 0, 0, 0)
        brand_text.setSpacing(1)
        brand_title = QLabel(APP_NAME)
        brand_title.setStyleSheet("background:transparent; color:#f7f9ff; font-size:13px; font-weight:900;")
        brand_text.addWidget(brand_title)
        version = QLabel(f"Phiên bản {APP_VERSION}")
        version.setStyleSheet("background:transparent; color:#8b97ad; font-size:10px; font-weight:700;")
        brand_text.addWidget(version)
        brand_layout.addLayout(brand_text, 1)
        layout.addWidget(brand)

        create_label = QLabel("SẢN XUẤT")
        create_label.setStyleSheet("background:transparent; color:#6f7c91; font-size:10px; font-weight:900;")
        layout.addWidget(create_label)

        self.search_page_btn = self._sidebar_button("Tìm footage", self._tabler_icon_path("search.svg"))
        self.search_page_btn.clicked.connect(self._show_search_page)
        layout.addWidget(self.search_page_btn)

        self.video_page_btn = self._sidebar_button("Tạo video VEO3", self._tabler_icon_path("player-play.svg"))
        self.video_page_btn.clicked.connect(self._show_video_page)
        layout.addWidget(self.video_page_btn)
        self.video_page_btn.setVisible(SHOW_VEO3_MENU)

        self.muse_page_btn = self._sidebar_button("Tạo video Muse", self._tabler_icon_path("player-play.svg"))
        self.muse_page_btn.clicked.connect(self._show_muse_page)
        layout.addWidget(self.muse_page_btn)

        envato_wrap = QFrame()
        envato_wrap.setStyleSheet("background:transparent; border:0;")
        envato_layout = QGridLayout(envato_wrap)
        envato_layout.setContentsMargins(0, 0, 0, 0)
        envato_layout.setSpacing(0)
        self.envato_page_btn = self._sidebar_button("Đăng nhập Envato", self._tabler_icon_path("login-2.svg"))
        self.envato_page_btn.clicked.connect(lambda checked=False: self._show_envato_page(checked, True))
        envato_layout.addWidget(self.envato_page_btn, 0, 0)
        self.envato_status_dot = QLabel()
        self.envato_status_dot.setFixedSize(9, 9)
        self.envato_status_dot.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        envato_layout.addWidget(self.envato_status_dot, 0, 0, alignment=Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        layout.addWidget(envato_wrap)

        google_flow_wrap = QFrame()
        google_flow_wrap.setStyleSheet("background:transparent; border:0;")
        google_flow_layout = QGridLayout(google_flow_wrap)
        google_flow_layout.setContentsMargins(0, 0, 0, 0)
        google_flow_layout.setSpacing(0)
        self.google_flow_page_btn = self._sidebar_button("Đăng nhập Google Flow", self._tabler_icon_path("brand-google.svg"))
        self.google_flow_page_btn.clicked.connect(lambda checked=False: self._show_google_flow_page(checked, True))
        google_flow_layout.addWidget(self.google_flow_page_btn, 0, 0)
        self.google_flow_status_dot = QLabel()
        self.google_flow_status_dot.setFixedSize(9, 9)
        self.google_flow_status_dot.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        google_flow_layout.addWidget(self.google_flow_status_dot, 0, 0, alignment=Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        layout.addWidget(google_flow_wrap)
        google_flow_wrap.setVisible(SHOW_GOOGLE_FLOW_MENU)

        muse_wrap = QFrame()
        muse_wrap.setStyleSheet("background:transparent; border:0;")
        muse_layout = QGridLayout(muse_wrap)
        muse_layout.setContentsMargins(0, 0, 0, 0)
        muse_layout.setSpacing(0)
        self.muse_login_page_btn = self._sidebar_button("Đăng nhập Muse", self._tabler_icon_path("login-2.svg"))
        self.muse_login_page_btn.clicked.connect(lambda checked=False: self._show_muse_login_page(checked, True))
        muse_layout.addWidget(self.muse_login_page_btn, 0, 0)
        self.muse_status_dot = QLabel()
        self.muse_status_dot.setFixedSize(9, 9)
        self.muse_status_dot.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.muse_status_dot.setStyleSheet("background:#6f7c91; border-radius:4px;")
        muse_layout.addWidget(self.muse_status_dot, 0, 0, alignment=Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        layout.addWidget(muse_wrap)

        meta_wrap = QFrame()
        meta_wrap.setStyleSheet("background:transparent; border:0;")
        meta_layout = QGridLayout(meta_wrap)
        meta_layout.setContentsMargins(0, 0, 0, 0)
        meta_layout.setSpacing(0)
        self.meta_login_page_btn = self._sidebar_button("Đăng nhập Meta AI", self._tabler_icon_path("login-2.svg"))
        self.meta_login_page_btn.clicked.connect(lambda checked=False: self._show_meta_login_page(checked, True))
        meta_layout.addWidget(self.meta_login_page_btn, 0, 0)
        self.meta_status_dot = QLabel()
        self.meta_status_dot.setFixedSize(9, 9)
        self.meta_status_dot.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.meta_status_dot.setStyleSheet("background:#6f7c91; border-radius:4px;")
        meta_layout.addWidget(self.meta_status_dot, 0, 0, alignment=Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        layout.addWidget(meta_wrap)
        meta_wrap.setVisible(SHOW_META_LOGIN_MENU)

        manage_label = QLabel("QUẢN LÝ")
        manage_label.setStyleSheet("background:transparent; color:#6f7c91; font-size:10px; font-weight:900; margin-top:8px;")
        layout.addWidget(manage_label)

        self.settings_page_btn = self._sidebar_button("Cài đặt", self._tabler_icon_path("settings.svg"))
        self.settings_page_btn.clicked.connect(self._open_settings_from_sidebar)
        layout.addWidget(self.settings_page_btn)

        self.guide_page_btn = self._sidebar_button("Hướng dẫn", self._tabler_icon_path("book.svg"))
        self.guide_page_btn.clicked.connect(self._open_guide_from_sidebar)
        layout.addWidget(self.guide_page_btn)

        layout.addStretch(1)
        layout.addWidget(self._build_sidebar_credit())
        return wrapper

    def _build_sidebar_credit(self) -> QWidget:
        """Khối bản quyền ở chân sidebar."""
        credit = QFrame()
        credit.setObjectName("SidebarCredit")
        credit.setStyleSheet("""
            QFrame#SidebarCredit { background:transparent; border:0; border-top:1px solid #172133; }
            QLabel { background:transparent; }
        """)
        credit_layout = QVBoxLayout(credit)
        credit_layout.setContentsMargins(4, 10, 4, 0)
        credit_layout.setSpacing(1)
        caption = QLabel("PHÁT TRIỂN BỞI")
        caption.setStyleSheet("color:#6f7c91; font-size:9px; font-weight:900; letter-spacing:1px;")
        credit_layout.addWidget(caption)
        author = QLabel(APP_AUTHOR)
        author.setStyleSheet("color:#e2e8f5; font-size:12px; font-weight:800;")
        credit_layout.addWidget(author)
        notice = QLabel(f"© {APP_COPYRIGHT_YEAR} · All rights reserved")
        notice.setStyleSheet("color:#6f7c91; font-size:10px;")
        credit_layout.addWidget(notice)
        credit.setToolTip(f"{APP_NAME} v{APP_VERSION}\n{APP_COPYRIGHT}")
        return credit

    def _sidebar_button(self, text: str, icon_path: Path) -> QPushButton:
        button = QPushButton(text)
        button.setObjectName("SidebarButton")
        button.setCheckable(True)
        button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.setMinimumHeight(40)
        button.setIcon(QIcon(str(icon_path)))
        button.setIconSize(QSize(18, 18))
        button.setStyleSheet(self._sidebar_button_style(False))
        return button

    @staticmethod
    def _sidebar_button_style(active: bool = False) -> str:
        if active:
            return """
                QPushButton {
                    background:#251957;
                    border:1px solid #7255e8;
                    border-radius:7px;
                    color:#ffffff;
                    padding:10px 12px;
                    text-align:left;
                    font-weight:800;
                }
                QPushButton:hover { background:#2d1f64; }
            """
        return """
            QPushButton {
                background:transparent;
                border:1px solid transparent;
                border-radius:7px;
                color:#c7d2e3;
                padding:10px 12px;
                text-align:left;
                font-weight:700;
            }
            QPushButton:hover {
                background:#101827;
                color:#ffffff;
            }
            QPushButton:disabled {
                background:transparent;
                color:#4b5668;
            }
        """

    @staticmethod
    def _tabler_icon_path(name: str) -> Path:
        return app_icon_path().parent / "tabler" / name

    def _build_search_page(self) -> QWidget:
        wrapper = QWidget()
        layout = QHBoxLayout(wrapper)
        layout.setContentsMargins(8, 6, 8, 6)
        layout.setSpacing(6)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.setHandleWidth(1)
        splitter.setStyleSheet("QSplitter::handle { background:#1b283b; }")
        splitter.addWidget(self._build_queue_panel())
        splitter.addWidget(self._build_result_panel())
        splitter.setSizes([430, 850])
        layout.addWidget(splitter, 1)
        return wrapper

    def _build_queue_panel(self) -> QWidget:
        wrapper = QFrame()
        wrapper.setObjectName("QueuePanel")
        wrapper.setStyleSheet("""
            QFrame#QueuePanel {
                background:#0c1422;
                border:0;
                border-radius:0;
            }
        """)
        layout = QVBoxLayout(wrapper)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(8)

        file_row = QHBoxLayout()
        file_row.setSpacing(8)
        self.csv_path_edit = QLineEdit()
        self.csv_path_edit.setPlaceholderText("Chọn file CSV project")
        self.csv_path_edit.setMinimumHeight(34)
        self.csv_path_edit.setStyleSheet("background:#0b1220; border:1px solid #233047; border-radius:7px; color:#e5edf8; padding:7px 10px;")
        file_row.addWidget(self.csv_path_edit, 1)

        choose_btn = QPushButton("Chọn CSV")
        choose_btn.setIcon(QIcon(str(self._tabler_icon_path("folder-open.svg"))))
        choose_btn.setIconSize(QSize(16, 16))
        choose_btn.setMinimumHeight(34)
        choose_btn.setStyleSheet("QPushButton { background:#111b2d; border:1px solid #26364f; border-radius:7px; color:#f7f9ff; padding:7px 12px; font-weight:700; } QPushButton:hover { background:#17243a; border-color:#38506f; }")
        choose_btn.clicked.connect(self._choose_csv)
        file_row.addWidget(choose_btn)
        layout.addLayout(file_row)

        head = QHBoxLayout()
        title = QLabel("Danh sách footage")
        title.setStyleSheet("background:transparent; color:#9f7cff; font-size:15px; font-weight:800;")
        head.addWidget(title)
        head.addStretch(1)
        # Giống trang VEO3: "<xong> / <tổng> xong", xong = dòng đã có file footage (cột path).
        self.queue_done_label = QLabel("")
        self.queue_done_label.setStyleSheet("background:transparent; color:#6f7c91;")
        head.addWidget(self.queue_done_label)
        layout.addLayout(head)

        self.queue.table.setStyleSheet("""
            QTableWidget {
                background:#0d1625;
                alternate-background-color:#101b2d;
                border:1px solid #203049;
                border-radius:7px;
                gridline-color:#223149;
                selection-background-color:#1d2b45;
                selection-color:#ffffff;
            }
            QHeaderView::section {
                background:#142035;
                color:#b8c4d8;
                border:0;
                border-bottom:1px solid #23344d;
                padding:8px;
                font-weight:700;
            }
        """)
        layout.addWidget(self.queue.table, 1)

        self.queue_summary_label = QLabel("0 yêu cầu trong hàng đợi")
        self.queue_summary_label.setVisible(False)
        layout.addWidget(self.queue_summary_label)

        self.current_label = QLabel("Đang xử lý: -")
        self.current_label.setVisible(False)
        layout.addWidget(self.current_label)

        self.progress_label = QLabel("")
        self.progress_label.setVisible(False)
        layout.addWidget(self.progress_label)

        progress_row = QHBoxLayout()
        progress_row.setSpacing(8)
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_bar.setTextVisible(False)
        self.progress_bar.setFixedHeight(8)
        self.progress_bar.setStyleSheet("""
            QProgressBar { background:#17233a; border:0; border-radius:4px; }
            QProgressBar::chunk { background:#7c3aed; border-radius:4px; }
        """)
        progress_row.addWidget(self.progress_bar, 1)
        self.progress_percent_label = QLabel("0%")
        self.progress_percent_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.progress_percent_label.setFixedWidth(42)
        self.progress_percent_label.setStyleSheet("background:transparent; color:#f7f9ff; font-weight:800;")
        progress_row.addWidget(self.progress_percent_label)
        layout.addLayout(progress_row)

        action_row = QHBoxLayout()
        action_row.setSpacing(10)
        self.start_btn = QPushButton("Bắt đầu tìm")
        self.start_btn.setIcon(QIcon(str(self._tabler_icon_path("player-play.svg"))))
        self.start_btn.setIconSize(QSize(16, 16))
        self.start_btn.setObjectName("MonitorStartButton")
        self.start_btn.setMinimumHeight(42)
        self.start_btn.setStyleSheet("""
            QPushButton { background:#16a34a; border:1px solid #4ade80; border-radius:7px; color:#ffffff; padding:7px 14px; font-weight:800; }
            QPushButton:hover { background:#22c55e; border:1px solid #86efac; }
            QPushButton:pressed { background:#15803d; border:1px solid #22c55e; }
            QPushButton:disabled { background:#11331f; border:1px solid #1f6b3a; color:#7fb995; }
        """)
        self.start_btn.clicked.connect(self._start_search)
        action_row.addWidget(self.start_btn, 1)

        self.stop_btn = QPushButton("Dừng")
        self.stop_btn.setIcon(QIcon(str(self._tabler_icon_path("square.svg"))))
        self.stop_btn.setIconSize(QSize(14, 14))
        self.stop_btn.setObjectName("MonitorStopButton")
        self.stop_btn.setMinimumHeight(42)
        self.stop_btn.setEnabled(False)
        self.stop_btn.setStyleSheet("""
            QPushButton { background:#dc2626; border:1px solid #f87171; border-radius:7px; color:#ffffff; padding:7px 14px; font-weight:800; }
            QPushButton:hover { background:#ef4444; border:1px solid #fca5a5; }
            QPushButton:pressed { background:#b91c1c; border:1px solid #ef4444; }
            QPushButton:disabled { background:#3a1518; color:#c98a8a; border:1px solid #7f1d1d; }
        """)
        self.stop_btn.clicked.connect(self._stop_active_workflow)
        action_row.addWidget(self.stop_btn, 1)
        layout.addLayout(action_row)

        self.import_db_btn = QPushButton("Import DB")
        self.import_db_btn.clicked.connect(self._start_asset_library_import)
        self.import_db_btn.setVisible(SHOW_TEMP_IMPORT_DB_BUTTON)
        layout.addWidget(self.import_db_btn)

        self._refresh_start_enabled()
        return wrapper

    def _build_google_flow_page(self) -> QWidget:
        wrapper = QFrame()
        wrapper.setStyleSheet("background:#0e1624;")
        layout = QVBoxLayout(wrapper)
        layout.setContentsMargins(8, 6, 8, 6)
        layout.setSpacing(8)

        header = QHBoxLayout()
        header.setSpacing(8)
        header.addStretch(1)

        self.google_flow_ws_status_dot = QLabel()
        self.google_flow_ws_status_dot.setFixedSize(10, 10)
        self._set_google_flow_ws_status(False)
        header.addWidget(self.google_flow_ws_status_dot)

        self.google_flow_ws_check_btn = QPushButton("Kiểm tra client")
        self.google_flow_ws_check_btn.clicked.connect(self._check_google_flow_websocket)
        header.addWidget(self.google_flow_ws_check_btn)

        open_btn = QPushButton("Mở Google Flow")
        open_btn.clicked.connect(self._open_google_flow_home)
        header.addWidget(open_btn)

        check_btn = QPushButton("Kiểm tra đăng nhập")
        check_btn.clicked.connect(self._check_google_flow_login)
        header.addWidget(check_btn)
        layout.addLayout(header)

        self.google_flow_browser_view.setMinimumHeight(360)
        self.google_flow_browser_view.setStyleSheet("border:1px solid #27364d; border-radius:8px;")
        layout.addWidget(self.google_flow_browser_view, 1)
        return wrapper

    def _set_google_flow_ws_status(self, connected: bool, tooltip: str = "") -> None:
        color = "#22c55e" if connected else "#ef4444"
        border = "#86efac" if connected else "#fca5a5"
        self.google_flow_ws_status_dot.setStyleSheet(
            f"background:{color}; border:1px solid {border}; border-radius:5px;"
        )
        self.google_flow_ws_status_dot.setToolTip(tooltip or (
            "Extension Google Flow đã kết nối" if connected else "Extension Google Flow chưa kết nối"
        ))

    def _check_google_flow_websocket(self) -> None:
        self.google_flow_ws_check_btn.setEnabled(False)
        self.google_flow_ws_check_btn.setText("Đang kiểm tra...")
        self.google_flow_extension_ws.ping()

    def _on_google_flow_ws_ping_finished(self, connected: bool) -> None:
        self._set_google_flow_ws_status(
            connected,
            "Ping thành công" if connected else "Không nhận được pong từ extension Google Flow",
        )
        self.google_flow_ws_check_btn.setText("Kiểm tra client")
        self.google_flow_ws_check_btn.setEnabled(True)

    def _on_google_flow_ws_client_changed(self, connected: bool) -> None:
        self._set_google_flow_ws_status(
            connected,
            "Client WebSocket đã kết nối; chưa kiểm tra ping" if connected else "Chưa có client WebSocket nào kết nối",
        )
        self._append_log(
            "SUCCESS" if connected else "WARN",
            "WebSocket extension Google Flow đã kết nối." if connected else "WebSocket extension Google Flow đã mất kết nối.",
        )

    def _on_google_flow_ws_listening_changed(self, listening: bool, message: str) -> None:
        if not listening:
            self._set_google_flow_ws_status(False)
            if message and message != "WebSocket server đã dừng":
                self._append_log("WARN", f"WebSocket extension Google Flow: {message}")

    def _account_login_page(self, panel: QWidget, title: QWidget, view: QWidget, actions) -> QWidget:
        """Tab Đăng nhập Muse/Meta AI: cột tài khoản bên trái (kéo được độ rộng), trình duyệt cao hết cỡ bên phải."""
        wrapper = QFrame()
        wrapper.setStyleSheet("background:#0e1624;")
        layout = QHBoxLayout(wrapper)
        layout.setContentsMargins(8, 6, 8, 6)
        layout.setSpacing(0)
        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.setChildrenCollapsible(False)
        splitter.setHandleWidth(8)
        splitter.setStyleSheet("QSplitter::handle { background:transparent; }")
        splitter.addWidget(panel)

        browser = QWidget()
        browser_layout = QVBoxLayout(browser)
        browser_layout.setContentsMargins(0, 0, 0, 0)
        browser_layout.setSpacing(6)
        header = QHBoxLayout()
        header.setSpacing(6)
        if isinstance(title, QLabel):
            title.setStyleSheet("background:transparent; color:#aab5c5;")
            header.addWidget(title, 1)
        else:
            header.addWidget(title)
            header.addStretch(1)
        for text, slot in actions:
            button = QPushButton(text)
            button.clicked.connect(slot)
            header.addWidget(button)
        browser_layout.addLayout(header)
        view.setMinimumHeight(360)
        view.setStyleSheet("border:1px solid #27364d; border-radius:8px;")
        browser_layout.addWidget(view, 1)
        splitter.addWidget(browser)

        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([380, 1320])
        layout.addWidget(splitter)
        return wrapper

    def _build_muse_login_page(self) -> QWidget:
        self.muse_accounts_panel = MuseAccountsPanel(
            self.muse_accounts, lambda: any(lane[3].running for lane in self.muse_lanes),
        )
        self.muse_accounts_panel.lane_ids = self._muse_lane_ids
        self.muse_accounts_panel.extra_lanes = [(f"Muse {i}", lane[2]) for i, lane in enumerate(self.muse_lanes[1:], start=2)]
        # Mỗi luồng một trình duyệt: Muse 1 (tài khoản luồng chính), Muse 2/3 (tài khoản luồng 2/3 của chế độ
        # Muse ×2/×3), chọn bằng thanh nút gạt có chấm trạng thái đăng nhập của từng luồng.
        self.muse_browser_tabs = LaneTabs()
        for i, view in enumerate((self.muse_browser_view, self.muse2_browser_view, self.muse3_browser_view), start=1):
            self.muse_browser_tabs.add_tab(view, f"Muse {i}")
        self.muse_browser_tabs.currentChanged.connect(self._on_muse_tab_changed)
        for index, (_browser, client, _accounts, _runner) in enumerate(self.muse_lanes):
            self.muse_browser_tabs.set_dot(index, MuseVideoPage._state_color(client.state))
            client.state_changed.connect(
                lambda state, message, i=index: self.muse_browser_tabs.set_dot(i, MuseVideoPage._state_color(state))
            )
        return self._account_login_page(
            # Không có nút Mở Muse/Kiểm tra đăng nhập: trang tự mở và tự kiểm tra (chấm trạng thái trên từng nút).
            self.muse_accounts_panel, self.muse_browser_tabs, self.muse_browser_tabs.stack, (),
        )

    def _muse_lane_ids(self) -> tuple[str, ...]:
        """Tài khoản đang mở ở tab Muse 1 / Muse 2 / Muse 3 (đánh dấu xanh trong danh sách)."""
        return tuple(lane[2].current_id for lane in self.muse_lanes)

    def _on_muse_tab_changed(self, index: int) -> None:
        self._on_muse_accounts_changed()
        if index >= 1 and not self.chat_video.running:
            _browser, client, accounts, _runner = self.muse_lanes[index]
            # Xác nhận đăng nhập tài khoản luồng 2/3 (chấm trên nút) bằng trang điều khiển của luồng đó.
            if accounts.current() is not None:
                client.ensure_ready(lambda ok, message: None)

    def _muse_lane_tab(self) -> int:
        """Tab trình duyệt Muse đang xem (0 = Muse 1)."""
        tabs = getattr(self, "muse_browser_tabs", None)
        return tabs.currentIndex() if tabs is not None else 0

    def _open_muse_home(self) -> None:
        lane = self._muse_lane_tab()
        if lane >= 1:
            browser, _client, accounts, _runner = self.muse_lanes[lane]
            if accounts.current() is None:
                self._append_log(
                    "WARN",
                    f"Luồng Muse {lane + 1} chưa có tài khoản: cần ít nhất {lane + 1} tài khoản Muse (⋮ → Dùng cho Muse {lane + 1}).",
                )
                return
            browser.load_url(MUSE_HOME_URL)
            return
        self._pending_muse_login_check_after_load = True
        self._set_muse_login_state(LOGIN_CHECKING)
        self.muse_browser.load_url(MUSE_HOME_URL)

    def _on_muse_accounts_changed(self) -> None:
        # Luồng 1 vừa đổi sang đúng tài khoản luồng 2/3 (hoặc tài khoản luồng đó bị xóa): luồng đó nhận tài khoản khác.
        # Không làm khi đang tạo video (gate tự xử lý) hay khi đang kiểm tra lần lượt mọi tài khoản.
        chat_video = getattr(self, "chat_video", None)
        if chat_video is not None and not chat_video.running and not self.muse_accounts.busy:
            for lane in self.muse_lanes[1:]:
                lane[2].assign_idle()
        names = []
        for _browser, _client, accounts, _runner in self.muse_lanes:
            account = accounts.current()
            names.append(account.name if account is not None else "chưa có tài khoản")
        if hasattr(self, "muse_browser_tabs"):
            for index, name in enumerate(names):
                self.muse_browser_tabs.set_detail(index, name)
        total = len(self.muse_accounts_store.accounts)
        if hasattr(self, "muse_page"):
            self.muse_page.set_account_text(f"Tài khoản: {names[0]} · {self.muse_accounts.available_count()}/{self.muse_accounts.rotation_count()} còn hạn mức tuần" if total else "")
            self.muse_page.set_account2_text(f"Tài khoản: {names[1]}" if total else "")
            self.muse_page.set_account3_text(f"Tài khoản: {names[2]}" if total else "")
        if hasattr(self, "muse_accounts_panel"):
            self.muse_accounts_panel.refresh()
        # Tab Muse 2/3 tự mở Muse bằng tài khoản của luồng (đổi tài khoản thì trang cũ bị thay, mở lại).
        for browser, _client, accounts, _runner in self.muse_lanes[1:]:
            if accounts.current() is not None and "muse.ai" not in browser.current_url():
                browser.load_url(MUSE_HOME_URL)
        if self._muse_lane_tab() >= 1:
            return
        # Vừa đổi tài khoản khi đang xem tab Đăng nhập Muse: mở Muse bằng tài khoản mới.
        if hasattr(self, "page_stack") and self.page_stack.currentWidget() is self.muse_login_page:
            if "muse.ai" not in self.muse_browser.current_url():
                self._open_muse_home()

    def _check_muse_login(self) -> None:
        lane = self._muse_lane_tab()
        if lane >= 1:
            # Luồng 2/3: kiểm tra bằng đọc hạn mức (cũng xác nhận đăng nhập) trên trang điều khiển của luồng đó.
            accounts = self.muse_lanes[lane][2]
            if self.chat_video.running:
                self._append_log("INFO", f"Đang tạo video: luồng Muse {lane + 1} tự kiểm tra trước mỗi tin.")
            elif accounts.current() is not None:
                accounts.check_current(lambda account, error: None)
            return
        self._set_muse_login_state(LOGIN_CHECKING)
        if "muse.ai" not in self.muse_browser.current_url():
            self._open_muse_home()
            return
        self._muse_login_check_attempts = 0
        self.muse_browser.run_javascript(muse_dom_scripts.STATE_JS, self._handle_muse_login_check_result)

    def _maybe_check_muse_login_after_load(self, ok: bool) -> None:
        if not self._pending_muse_login_check_after_load:
            return
        self._pending_muse_login_check_after_load = False
        if not ok:
            self._set_muse_login_state(LOGIN_NOT_LOGGED_IN)
            self._append_log("WARN", "Không load được Muse để kiểm tra đăng nhập.")
            return
        # Chat Muse render sau khi load xong (hydrate + đánh thức VM): kiểm tra lại vài lần.
        self._muse_login_check_attempts = 0
        QTimer.singleShot(2000, lambda: self.muse_browser.run_javascript(muse_dom_scripts.STATE_JS, self._handle_muse_login_check_result))

    def _handle_muse_login_check_result(self, raw_result: object) -> None:
        try:
            result = json.loads(raw_result) if isinstance(raw_result, str) else {}
        except json.JSONDecodeError:
            result = {}
        data = result.get("data") if isinstance(result.get("data"), dict) else {}
        attempts = getattr(self, "_muse_login_check_attempts", 0)
        if not data.get("logged_in") and not data.get("not_logged_in") and attempts < 10:
            self._muse_login_check_attempts = attempts + 1
            QTimer.singleShot(2000, lambda: self.muse_browser.run_javascript(muse_dom_scripts.STATE_JS, self._handle_muse_login_check_result))
            return
        if data.get("logged_in"):
            self._set_muse_login_state(LOGIN_LOGGED_IN)
            self._append_log("SUCCESS", "Muse session: đã đăng nhập.")
        elif data.get("not_logged_in"):
            self._set_muse_login_state(LOGIN_NOT_LOGGED_IN)
            self._append_log("WARN", "Muse session: chưa đăng nhập.")
        else:
            self._set_muse_login_state(LOGIN_NOT_CHECKED)
            self._append_log("WARN", f"Chưa xác nhận được đăng nhập Muse (trang chưa tải xong?). debug={data or result}")

    def _on_muse_client_state(self, state: str, message: str) -> None:
        """Trang điều khiển Muse (luôn "hiển thị") vừa xác định đăng nhập: cập nhật chấm ở menu Đăng nhập Muse."""
        if state == MUSE_READY and self.muse_login_state != LOGIN_LOGGED_IN:
            self._set_muse_login_state(LOGIN_LOGGED_IN)
            self._append_log("SUCCESS", "Muse session: đã đăng nhập.")
        elif state == MUSE_NOT_LOGGED_IN and self.muse_login_state != LOGIN_NOT_LOGGED_IN:
            self._set_muse_login_state(LOGIN_NOT_LOGGED_IN)
            self._append_log("WARN", "Muse session: chưa đăng nhập.")
        elif state == MUSE_ERROR and self.muse_login_state == LOGIN_CHECKING:
            self._set_muse_login_state(LOGIN_NOT_CHECKED)
            self._append_log("WARN", f"Chưa xác nhận được đăng nhập Muse: {message}")

    def _set_muse_login_state(self, state: str) -> None:
        self.muse_login_state = state
        color = {LOGIN_LOGGED_IN: "#22c55e", LOGIN_NOT_LOGGED_IN: "#ef4444", LOGIN_CHECKING: "#facc15"}.get(state, "#6f7c91")
        if hasattr(self, "muse_status_dot"):
            self.muse_status_dot.setStyleSheet(f"background:{color}; border-radius:4px;")

    # ---------- Meta AI: tab đăng nhập (giống Muse) ----------

    def _build_meta_login_page(self) -> QWidget:
        self.meta_accounts_panel = MetaAccountsPanel(self.meta_accounts, lambda: self.meta_runner.running)
        self.meta_browser_title = QLabel("")
        return self._account_login_page(
            self.meta_accounts_panel, self.meta_browser_title, self.meta_browser_view,
            (("Mở Meta AI", self._open_meta_home), ("Kiểm tra đăng nhập", self._check_meta_login)),
        )

    def _open_meta_home(self) -> None:
        self._pending_meta_login_check_after_load = True
        self._set_meta_login_state(LOGIN_CHECKING)
        self.meta_browser.load_url(META_HOME_URL)

    def _on_meta_accounts_changed(self) -> None:
        account = self.meta_accounts.current()
        name = account.name if account is not None else "chưa có tài khoản (đăng nhập tay)"
        if hasattr(self, "meta_browser_title"):
            self.meta_browser_title.setText(f"Trình duyệt Meta AI · {name}")
        total = len(self.meta_accounts_store.accounts)
        if hasattr(self, "muse_page"):
            self.muse_page.set_meta_account_text(
                f"Tài khoản: {name} · {self.meta_accounts.available_count()}/{total} dùng được" if total else ""
            )
        if hasattr(self, "page_stack") and self.page_stack.currentWidget() is self.meta_login_page:
            if "meta.ai" not in self.meta_browser.current_url():
                self._open_meta_home()

    def _check_meta_login(self) -> None:
        self._set_meta_login_state(LOGIN_CHECKING)
        if "meta.ai" not in self.meta_browser.current_url():
            self._open_meta_home()
            return
        self._meta_login_check_attempts = 0
        self.meta_browser.run_javascript(meta_dom_scripts.STATE_JS, self._handle_meta_login_check_result)

    def _maybe_check_meta_login_after_load(self, ok: bool) -> None:
        if not self._pending_meta_login_check_after_load:
            return
        self._pending_meta_login_check_after_load = False
        # meta.ai chuyển hướng ngay khi mở: lần load đầu báo ok=False dù trang vẫn mở bình thường sau đó,
        # nên không kết luận theo `ok` mà đọc trạng thái trang (STATE_JS thử lại vài lần).
        if not ok:
            self._append_log("INFO", "Meta AI đang chuyển hướng, chờ trang tải xong để kiểm tra đăng nhập.")
        self._meta_login_check_attempts = 0
        QTimer.singleShot(2000, lambda: self.meta_browser.run_javascript(meta_dom_scripts.STATE_JS, self._handle_meta_login_check_result))

    def _handle_meta_login_check_result(self, raw_result: object) -> None:
        try:
            result = json.loads(raw_result) if isinstance(raw_result, str) else {}
        except json.JSONDecodeError:
            result = {}
        data = result.get("data") if isinstance(result.get("data"), dict) else {}
        attempts = getattr(self, "_meta_login_check_attempts", 0)
        if not data.get("logged_in") and not data.get("not_logged_in") and attempts < 10:
            self._meta_login_check_attempts = attempts + 1
            QTimer.singleShot(2000, lambda: self.meta_browser.run_javascript(meta_dom_scripts.STATE_JS, self._handle_meta_login_check_result))
            return
        if data.get("logged_in"):
            self._set_meta_login_state(LOGIN_LOGGED_IN)
            self._append_log("SUCCESS", "Meta AI session: đã đăng nhập.")
        elif data.get("not_logged_in"):
            self._set_meta_login_state(LOGIN_NOT_LOGGED_IN)
            self._append_log("WARN", "Meta AI session: chưa đăng nhập.")
        else:
            self._set_meta_login_state(LOGIN_NOT_CHECKED)
            self._append_log("WARN", f"Chưa xác nhận được đăng nhập Meta AI (trang chưa tải xong?). debug={data or result}")

    def _set_meta_login_state(self, state: str) -> None:
        self.meta_login_state = state
        color = {LOGIN_LOGGED_IN: "#22c55e", LOGIN_NOT_LOGGED_IN: "#ef4444", LOGIN_CHECKING: "#facc15"}.get(state, "#6f7c91")
        if hasattr(self, "meta_status_dot"):
            self.meta_status_dot.setStyleSheet(f"background:{color}; border-radius:4px;")

    def _build_settings_page(self) -> QWidget:
        wrapper = QFrame()
        wrapper.setObjectName("SettingsPage")
        wrapper.setStyleSheet("QFrame#SettingsPage { background:#0c1422; border:0; }")
        layout = QVBoxLayout(wrapper)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(0)

        self.settings_panel = SettingsPage(self.settings, self)
        self.settings_panel.save_requested.connect(self._save_settings_from_page)
        self.settings_panel.reset_requested.connect(self._reload_settings_page)
        self.settings_panel.browser_cache_clear_requested.connect(self._clear_browser_cache)
        self._pending_browser_cache_profiles: set[QWebEngineProfile] = set()

        layout.addWidget(self.settings_panel, 1)
        return wrapper

    def _clear_browser_cache(self) -> None:
        if self._pending_browser_cache_profiles:
            return

        runners = (
            self.runner, self.downloader, self.video_runner,
            self.muse_runner, self.muse2_runner, self.muse3_runner, self.meta_runner,
        )
        account_managers = (self.muse_accounts, self.muse2_accounts, self.muse3_accounts, self.meta_accounts)
        status = self.settings_panel.browser_cache_status
        if any(runner.running for runner in runners) or any(manager.busy for manager in account_managers):
            status.setText("Hãy đợi tác vụ đang chạy hoàn tất rồi thử lại.")
            return

        profiles = self.findChildren(QWebEngineProfile)
        if not profiles:
            status.setText("Chưa có hồ sơ trình duyệt nào được mở.")
            return

        status.setText("Đang xóa cache trình duyệt…")
        self._pending_browser_cache_profiles.update(profiles)
        self.centralWidget().setEnabled(False)
        for profile in profiles:
            profile.clearHttpCacheCompleted.connect(self._on_browser_cache_cleared)
            profile.clearHttpCache()

    def _on_browser_cache_cleared(self) -> None:
        profile = self.sender()
        profile.clearHttpCacheCompleted.disconnect(self._on_browser_cache_cleared)
        self._pending_browser_cache_profiles.remove(profile)
        if not self._pending_browser_cache_profiles:
            self.centralWidget().setEnabled(True)
            self.settings_panel.browser_cache_status.setText("Đã xóa cache trình duyệt.")

    def _save_settings_from_page(self) -> None:
        if not hasattr(self, "settings_panel"):
            return
        old_proxy_signature = proxy_signature(self.settings)
        self.settings = self.settings_panel.settings()
        save_settings(self.settings)
        self._apply_settings(self.settings, announce=True)
        self._append_log("SUCCESS", "Đã lưu cài đặt.")
        if proxy_signature(self.settings) != old_proxy_signature:
            self._append_log("WARN", "Proxy đã thay đổi. Cần khởi động lại app để áp dụng proxy cho browser Envato.")

    def _reload_settings_page(self) -> None:
        if hasattr(self, "settings_panel"):
            self.settings_panel.load_settings(self.settings)
        self._append_log("INFO", "Đã tải lại cài đặt hiện tại.")

    def _build_guide_page(self) -> QWidget:
        wrapper = QFrame()
        wrapper.setObjectName("GuidePage")
        wrapper.setStyleSheet("""
            QFrame#GuidePage { background:#0c1422; border:0; }
            QFrame#GuideCard { background:#0f1726; border:1px solid #203049; border-radius:8px; }
            QLabel#GuideTitle { color:#f7f9ff; font-size:20px; font-weight:900; }
            QLabel#GuideStepTitle { color:#c4b5fd; font-size:14px; font-weight:800; }
            QLabel#GuideText { color:#b8c4d8; font-size:13px; line-height:145%; }
        """)
        layout = QVBoxLayout(wrapper)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(12)

        title = QLabel("Hướng dẫn")
        title.setObjectName("GuideTitle")
        layout.addWidget(title)

        steps = (
            ("1. Đăng nhập Envato", "Vào menu Đăng nhập Envato, bấm Chọn file… để nạp file cookie .txt (hoặc đăng nhập tay trong trình duyệt), tool tự kiểm tra đăng nhập."),
            ("2. Nạp CSV", "Quay lại Tìm footage, chọn file CSV project. Queue sẽ hiển thị từng beat cần tìm footage."),
            ("3. Chạy tìm footage", "Bấm Start Search để tool search, gom candidate và chọn result đại diện cho từng dòng."),
            ("4. Tải result", "Nếu bật auto download, tool tải sau mỗi row. Nếu tắt, chọn card trong Result rồi bấm Download."),
            ("5. Theo dõi log", "Bấm Logs ở góc phải vùng Result để mở panel log trượt ra, bấm lại để ẩn."),
        )
        for heading, body in steps:
            card = QFrame()
            card.setObjectName("GuideCard")
            card_layout = QVBoxLayout(card)
            card_layout.setContentsMargins(14, 12, 14, 12)
            card_layout.setSpacing(5)
            heading_label = QLabel(heading)
            heading_label.setObjectName("GuideStepTitle")
            card_layout.addWidget(heading_label)
            body_label = QLabel(body)
            body_label.setObjectName("GuideText")
            body_label.setWordWrap(True)
            card_layout.addWidget(body_label)
            layout.addWidget(card)

        layout.addStretch(1)
        about = QLabel(f"{APP_NAME} v{APP_VERSION}  ·  Phát triển bởi {APP_AUTHOR}  ·  {APP_COPYRIGHT}")
        about.setObjectName("GuideAbout")
        about.setAlignment(Qt.AlignmentFlag.AlignCenter)
        about.setStyleSheet("color:#6f7c91; font-size:11px; border-top:1px solid #203049; padding-top:10px;")
        layout.addWidget(about)
        return wrapper

    def _build_envato_page(self) -> QWidget:
        """Cột phiên Envato (file cookie) bên trái, browser Envato bên phải (vẫn chạy nền để search/download)."""
        self.envato_session_panel = EnvatoSessionPanel(self.envato_session)
        self.envato_session_panel.check_requested.connect(self._check_envato_login)
        self.envato_session_panel.set_login_state(self.login_state)
        title = QLabel("Trình duyệt Envato · chạy nền khi search và download")
        page = self._account_login_page(
            self.envato_session_panel, title, self.browser_view,
            (("Mở Envato", lambda: self.browser.load_url(ENVATO_HOME_URL)),
             ("Kiểm tra đăng nhập", self._check_envato_login),
             ("Kiểm tra proxy", self._open_proxy_check_page)),
        )
        return page

    def _on_envato_cookies_imported(self) -> None:
        """Cookie mới vừa ghi vào profile: mở lại Envato để trang dùng phiên mới rồi kiểm tra đăng nhập."""
        self._pending_login_check_after_load = True
        self._set_login_state(LOGIN_CHECKING)
        self.browser.load_url(ENVATO_HOME_URL)

    def _build_result_panel(self) -> QWidget:
        wrapper = QFrame()
        wrapper.setObjectName("ResultPanel")
        wrapper.setStyleSheet("QFrame#ResultPanel { background:#0c1422; border:0; }")
        layout = QVBoxLayout(wrapper)
        layout.setContentsMargins(8, 8, 6, 8)
        layout.setSpacing(6)

        grid_header = QHBoxLayout()
        grid_header.setSpacing(8)
        grid_title = QLabel("Kết quả")
        grid_title.setStyleSheet(SECTION_TITLE_STYLE)
        grid_header.addWidget(grid_title)
        self.grid_summary_label = QLabel("Đã chọn 0")
        self.grid_summary_label.setStyleSheet("background:transparent; color:#9aa7bd;")
        grid_header.addWidget(self.grid_summary_label)
        grid_header.addStretch(1)

        self.select_all_results_checkbox = QCheckBox("Chọn tất cả")
        self.select_all_results_checkbox.setTristate(True)
        self.select_all_results_checkbox.setCursor(Qt.CursorShape.PointingHandCursor)
        self.select_all_results_checkbox.clicked.connect(self._on_select_all_results_clicked)
        self.select_all_results_checkbox.setStyleSheet(
            """
            QCheckBox {
                background: transparent;
                color: #d6deee;
                font-weight: 700;
                spacing: 7px;
            }
            QCheckBox::indicator {
                width: 16px;
                height: 16px;
                border-radius: 4px;
                border: 1px solid #526680;
                background: #0f1726;
            }
            QCheckBox::indicator:checked {
                background: #22c55e;
                border: 1px solid #4ade80;
            }
            QCheckBox::indicator:indeterminate {
                background: #8b5cf6;
                border: 1px solid #a78bfa;
            }
            QCheckBox::indicator:disabled {
                background: #243044;
                border: 1px solid #34445e;
            }
            """
        )
        grid_header.addWidget(self.select_all_results_checkbox)

        self.download_btn = QPushButton("Tải về")
        self.download_btn.setIcon(QIcon(str(self._tabler_icon_path("download.svg"))))
        self.download_btn.setIconSize(QSize(15, 15))
        self.download_btn.setToolTip("Download các result đang chọn")
        self.download_btn.clicked.connect(self._download_results)
        self.download_btn.setMinimumWidth(108)
        self.download_btn.setMaximumHeight(30)
        self.download_btn.setStyleSheet(
            """
            QPushButton {
                background:#17243a;
                border:1px solid #2b3c56;
                border-radius:7px;
                color:#f7f9ff;
                padding:5px 10px;
                font-weight:700;
            }
            QPushButton:hover {
                background:#1d2d47;
                border:1px solid #46617f;
            }
            QPushButton:disabled {
                background:#172235;
                color:#6f7c91;
                border:1px solid #26364d;
            }
            """
        )
        grid_header.addWidget(self.download_btn)

        self.logs_btn = QPushButton("Nhật ký")
        self.logs_btn.setIcon(QIcon(str(self._tabler_icon_path("notes.svg"))))
        self.logs_btn.setIconSize(QSize(15, 15))
        self.logs_btn.setCheckable(True)
        self.logs_btn.setToolTip("Hiện/ẩn log chạy tool")
        self.logs_btn.clicked.connect(self._toggle_logs_drawer)
        self.logs_btn.setMinimumWidth(86)
        self.logs_btn.setMaximumHeight(30)
        self.logs_btn.setStyleSheet(self.download_btn.styleSheet())
        grid_header.addWidget(self.logs_btn)
        layout.addLayout(grid_header)

        self.grid_container = QWidget()
        self.grid_layout = QGridLayout(self.grid_container)
        self.grid_layout.setContentsMargins(8, 8, 8, 8)
        self.grid_layout.setHorizontalSpacing(10)
        self.grid_layout.setVerticalSpacing(10)
        self.grid_layout.setAlignment(Qt.AlignmentFlag.AlignTop)

        self.grid_scroll = QScrollArea()
        self.grid_scroll.setWidgetResizable(True)
        self.grid_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.grid_scroll.setWidget(self.grid_container)
        self.grid_scroll.verticalScrollBar().valueChanged.connect(self._schedule_visible_thumbnail_load)
        self.grid_scroll.setStyleSheet("QScrollArea { border:0; background:#0c1422; }")
        layout.addWidget(self.grid_scroll, 1)
        return wrapper

    def _build_log_drawer(self) -> QFrame:
        drawer = QFrame()
        drawer.setObjectName("LogDrawer")
        drawer.setMinimumWidth(0)
        drawer.setMaximumWidth(0)
        drawer.setStyleSheet("background:#0b1220; border-left:1px solid #1e2b40;")
        layout = QVBoxLayout(drawer)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(8)

        header = QHBoxLayout()
        title = QLabel("Nhật ký")
        title.setStyleSheet(SECTION_TITLE_STYLE)
        header.addWidget(title)
        header.addStretch(1)
        close_btn = QPushButton("Ẩn")
        close_btn.clicked.connect(lambda: self._toggle_logs_drawer(False))
        header.addWidget(close_btn)
        layout.addLayout(header)

        self.log_text = QTextEdit()
        self.log_text.setReadOnly(True)
        self.log_text.setStyleSheet("background:#0d1625; border:1px solid #203049; border-radius:7px; color:#d6deee; padding:4px;")
        layout.addWidget(self.log_text, 1)
        self.log_drawer = drawer
        return drawer

    def _toggle_logs_drawer(self, checked: bool | None = None) -> None:
        target_open = (not self._logs_open) if checked is None else bool(checked)
        self._logs_open = target_open
        if hasattr(self, "logs_btn"):
            self.logs_btn.setChecked(target_open)
        start_width = self.log_drawer.maximumWidth()
        end_width = 420 if target_open else 0
        self._log_drawer_anim = QPropertyAnimation(self.log_drawer, b"maximumWidth", self)
        self._log_drawer_anim.setDuration(180)
        self._log_drawer_anim.setStartValue(start_width)
        self._log_drawer_anim.setEndValue(end_width)
        self._log_drawer_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._log_drawer_anim.start()

    def _connect_runner(self) -> None:
        self.runner.row_updated.connect(self._update_queue_row)
        self.runner.candidate_found.connect(self._add_candidate_card)
        self.runner.candidate_pool_updated.connect(self._handle_candidate_pool_updated)
        self.runner.candidate_reselected.connect(self._replace_candidate_card_after_reselection)
        self.runner.candidate_reselection_failed.connect(self._handle_candidate_reselection_failed)
        self.runner.codex_session_changed.connect(self._handle_codex_session_changed)
        self.runner.row_selection_ready.connect(self._download_candidate_then_resume_search)
        self.runner.log_message.connect(self._append_log)
        self.runner.progress_changed.connect(self._update_progress)
        self.runner.run_started.connect(self._on_run_started)
        self.runner.run_finished.connect(self._on_run_finished)

    def _connect_downloader(self) -> None:
        self.downloader.log_message.connect(self._append_log)
        self.downloader.progress_changed.connect(self._update_download_progress)
        self.downloader.candidate_status_changed.connect(self._update_candidate_download_status)
        self.downloader.candidate_rejected_by_size.connect(self._handle_candidate_rejected_by_size)
        self.downloader.candidate_rejected_by_duplicate_path.connect(self._handle_candidate_rejected_by_duplicate_path)
        self.downloader.candidate_transfer_started.connect(self._handle_candidate_transfer_started)
        self.downloader.candidate_download_progress.connect(self._update_candidate_download_progress)
        self.downloader.run_started.connect(self._on_download_started)
        self.downloader.run_finished.connect(self._on_download_finished)

    def _choose_csv(self) -> None:
        path = choose_csv_file(self)
        if not path:
            return
        self.csv_path_edit.setText(path)
        self._load_csv(path)

    def _load_csv(self, path: str) -> None:
        try:
            self.rows = load_search_input_csv(path)
        except CsvLoadError as exc:
            QMessageBox.warning(self, "CSV không hợp lệ", str(exc))
            return

        self.csv_path = Path(path)
        prefilled, downloaded = apply_existing_asset_status(self.rows, self.csv_path)
        self.selected_candidates = []
        self.candidate_pools_by_row_id = {}
        self.rejected_candidate_ids_by_row_id = {}
        self.codex_session_id = ""
        self.queue.phase = "idle"
        self._clear_grid()
        self.queue.populate(self.rows)
        self.grid_scroll.setUpdatesEnabled(False)
        self._grid_relayout_suspended = True
        try:
            self._restore_recovery_for_loaded_csv()
            self._restore_asset_cards_from_csv_paths()
        finally:
            self._grid_relayout_suspended = False
            self._relayout_grid()
            self.grid_scroll.setUpdatesEnabled(True)
            self._schedule_visible_thumbnail_load()
        if hasattr(self, "csv_status_chip"):
            self.csv_status_chip.setText(f"Đã nạp {len(self.rows)} / {len(self.rows)}")
        self.queue_summary_label.setText(f"{len(self.rows)} yêu cầu trong hàng đợi")
        self._refresh_start_enabled()
        self._append_log("INFO", f"Đã import CSV: {Path(path).name} ({len(self.rows)} rows).")
        if prefilled or downloaded:
            self._append_log(
                "INFO",
                f"Bỏ qua {prefilled + downloaded} row đã có asset trong CSV "
                f"({prefilled} có sẵn từ trước, {downloaded} do tool tải ở lần chạy trước).",
            )
        self._sync_search_progress_from_rows()



    def _update_queue_row(self, row: SearchInputRow) -> None:
        self.queue.set_status(row.row_id, self.queue.row_status_text(row.status), self.queue.row_status_color(row.status))
        if self.queue.row_status_text(row.status):
            self.queue.scroll_to_row(row.row_id)
        if row.status in {ROW_SEARCHING, ROW_SCORING}:
            self.current_label.setText(f"Đang xử lý: {row.beat_id} - {row.visual_query}")
        self._update_queue_done_label()
        if not self.downloader.running:
            self._sync_search_progress_from_rows()

    def _add_candidate_card(self, candidate: StockCandidate, persist: bool = True) -> None:
        self._upsert_selected_candidate(candidate)
        self.displayed_source_rows.add(candidate.source_row_id)

        card = self.card_by_source_row_id.get(candidate.source_row_id)
        if card:
            old_candidate_id = card.candidate.candidate_id
            if old_candidate_id != candidate.candidate_id:
                self.card_by_candidate_id.pop(old_candidate_id, None)
                self.download_selected_candidate_ids.discard(old_candidate_id)
            card.update_candidate(candidate)
            card.set_selected_for_download(True, emit_signal=False)
        else:
            card = FootageCard(candidate)
            card.retry_requested.connect(self._retry_candidate_download)
            card.selection_changed.connect(self._handle_result_card_selection_changed)
            self._insert_card_in_row_order(card)
            self.card_by_source_row_id[candidate.source_row_id] = card
        self.card_by_candidate_id[candidate.candidate_id] = card
        self.download_selected_candidate_ids.add(candidate.candidate_id)
        self._request_relayout_grid()
        if persist:
            self._scroll_result_to_card(card)
        self._sync_result_selection_controls()
        self._refresh_start_enabled()
        if persist:
            self._save_recovery_state()

    def _update_candidate_download_status(self, candidate: StockCandidate) -> None:
        row = self._row_by_id(candidate.source_row_id)
        if row and str(candidate.path or "").strip():
            row.path = str(candidate.path or "").strip()
            row.provider = normalize_source_provider(candidate.provider) or row.provider
        card = self.card_by_candidate_id.get(candidate.candidate_id)
        if card:
            card.update_candidate(candidate)
        self.queue.set_status(
            candidate.source_row_id,
            self.queue.download_status_text(candidate.download_status),
            self.queue.download_status_color(candidate.download_status),
        )
        if self.queue.download_status_text(candidate.download_status):
            self.queue.scroll_to_row(candidate.source_row_id)
        self._update_queue_done_label()
        if not self.downloader.running:
            self._sync_search_progress_from_rows()
        self._save_recovery_state()
        self._refresh_start_enabled()

    def _update_candidate_download_progress(self, candidate: StockCandidate, status_text: str) -> None:
        """Hiển thị progress download gọn ngay trong cột STATUS."""
        self.queue.set_status(candidate.source_row_id, status_text, Qt.GlobalColor.cyan)
        self.queue.scroll_to_row(candidate.source_row_id)

    def _handle_candidate_transfer_started(self, candidate: StockCandidate) -> None:
        """Tiếp tục search row kế tiếp ngay khi transfer file đã bắt đầu."""
        if self._auto_download_waiting_candidate_id != candidate.candidate_id:
            return
        self._auto_download_waiting_candidate_id = ""
        if self.runner.is_paused_after_selection():
            self._append_log("INFO", f"{candidate.beat_id}: download đã bắt đầu, tiếp tục search row kế tiếp.")
            QTimer.singleShot(250, self.runner.resume_next_row)

    def _handle_candidate_pool_updated(self, row_id: str, pool: object, rejected_ids: object) -> None:
        """Lưu pool candidate theo row để có thể chọn lại khi download gặp điều kiện loại."""
        self.candidate_pools_by_row_id[row_id] = list(pool) if isinstance(pool, list) else []
        if isinstance(rejected_ids, set):
            self.rejected_candidate_ids_by_row_id[row_id] = set(rejected_ids)
        elif isinstance(rejected_ids, (list, tuple)):
            self.rejected_candidate_ids_by_row_id[row_id] = {str(item) for item in rejected_ids}
        else:
            self.rejected_candidate_ids_by_row_id.setdefault(row_id, set())
        self._save_recovery_state()

    def _handle_codex_session_changed(self, session_id: str) -> None:
        """Lưu lại session Codex CLI mới để resume cho các row sau, kể cả khi tắt/mở lại app."""
        self.codex_session_id = session_id
        self._save_recovery_state()

    def _handle_candidate_rejected_by_size(
        self,
        candidate: StockCandidate,
        actual_mb: float,
        max_mb: float,
        selected_format: str,
    ) -> None:
        if candidate.item_type != "stock-video":
            if self.downloader.running:
                self.downloader.continue_after_size_reject_without_replacement()
            return
        reason = f"{actual_mb:.1f} MB > {max_mb:.1f} MB"
        format_text = f", format={selected_format}" if selected_format else ""
        self._append_log("WARN", f"{candidate.beat_id}: loại candidate vượt dung lượng ({reason}{format_text}).")
        if not any(row.row_id == candidate.source_row_id for row in self.runner.rows):
            self.runner.set_reselection_context(
                self.rows,
                self.selected_candidates,
                self.candidate_pools_by_row_id,
                self.rejected_candidate_ids_by_row_id,
                csv_path=self.csv_path,
            )
        started = self.runner.reject_candidate_and_reselect(candidate, reason=reason)
        if started and self.settings.ai_scoring_enabled:
            self.queue.set_status(candidate.source_row_id, "Đang chấm điểm lại...", Qt.GlobalColor.magenta)
            self.queue.scroll_to_row(candidate.source_row_id)
        if not started and self.downloader.running:
            self.downloader.continue_after_size_reject_without_replacement()

    def _handle_candidate_rejected_by_duplicate_path(self, candidate: StockCandidate, path: str) -> None:
        reason = f"path đã được dùng: {path}"
        self._append_log("WARN", f"{candidate.beat_id}: loại candidate vì asset path đã được dùng bởi beat khác ({path}).")
        if not any(row.row_id == candidate.source_row_id for row in self.runner.rows):
            self.runner.set_reselection_context(
                self.rows,
                self.selected_candidates,
                self.candidate_pools_by_row_id,
                self.rejected_candidate_ids_by_row_id,
                csv_path=self.csv_path,
            )
        started = self.runner.reject_candidate_and_reselect(candidate, reason=reason)
        if started and self.settings.ai_scoring_enabled:
            self.queue.set_status(candidate.source_row_id, "Đang chấm điểm lại...", Qt.GlobalColor.magenta)
            self.queue.scroll_to_row(candidate.source_row_id)
        if not started and self.downloader.running:
            self.downloader.continue_after_size_reject_without_replacement()

    def _replace_candidate_card_after_reselection(
        self,
        old_candidate: StockCandidate,
        new_candidate: StockCandidate,
    ) -> None:
        """Thay card đại diện khi candidate cũ bị loại ở bước download."""
        was_selected_for_download = old_candidate.candidate_id in self.download_selected_candidate_ids
        self.selected_candidates = [
            candidate
            for candidate in self.selected_candidates
            if candidate.candidate_id != old_candidate.candidate_id
            and candidate.source_row_id != new_candidate.source_row_id
        ]
        self._upsert_selected_candidate(new_candidate)

        old_card = self.card_by_candidate_id.pop(old_candidate.candidate_id, None)
        card = self.card_by_source_row_id.get(new_candidate.source_row_id)
        if card:
            if old_card and old_card is not card and old_card in self.displayed_cards:
                self.displayed_cards.remove(old_card)
                old_card.deleteLater()
            previous_candidate_id = card.candidate.candidate_id
            if previous_candidate_id != new_candidate.candidate_id:
                self.card_by_candidate_id.pop(previous_candidate_id, None)
                self.download_selected_candidate_ids.discard(previous_candidate_id)
            card.update_candidate(new_candidate)
            card.set_selected_for_download(was_selected_for_download, emit_signal=False)
        else:
            card = old_card if old_card else FootageCard(new_candidate)
            if not old_card:
                card.retry_requested.connect(self._retry_candidate_download)
                card.selection_changed.connect(self._handle_result_card_selection_changed)
                self._insert_card_in_row_order(card)
            else:
                card.update_candidate(new_candidate)
            card.set_selected_for_download(was_selected_for_download, emit_signal=False)
            self.card_by_source_row_id[new_candidate.source_row_id] = card
            self.displayed_source_rows.add(new_candidate.source_row_id)

        self.card_by_candidate_id[new_candidate.candidate_id] = card
        self.download_selected_candidate_ids.discard(old_candidate.candidate_id)
        if was_selected_for_download:
            self.download_selected_candidate_ids.add(new_candidate.candidate_id)

        self.queue.set_status(
            new_candidate.source_row_id,
            self.queue.row_status_text(ROW_FOUND),
            self.queue.row_status_color(ROW_FOUND),
        )
        self.queue.scroll_to_row(new_candidate.source_row_id)
        self._request_relayout_grid()
        self._scroll_result_to_card(card)
        self._sync_result_selection_controls()
        self._refresh_start_enabled()
        self._save_recovery_state()
        if self.downloader.running:
            if self.downloader.replace_active_candidate_after_size_reject(new_candidate):
                self._auto_download_waiting_candidate_id = new_candidate.candidate_id
            else:
                self._append_log("WARN", f"{new_candidate.beat_id}: đã chọn lại candidate nhưng downloader không còn ở trạng thái chờ thay thế.")

    def _handle_candidate_reselection_failed(self, candidate: StockCandidate, error: str) -> None:
        self._append_log("ERROR", f"{candidate.beat_id}: không chọn lại được candidate thay thế. {error}")
        card = self.card_by_candidate_id.get(candidate.candidate_id)
        if card:
            card.set_retry_visible(True)
        self.queue.set_status(candidate.source_row_id, "Lỗi tải", Qt.GlobalColor.red)
        self.queue.scroll_to_row(candidate.source_row_id)
        if not self.downloader.running:
            self._sync_search_progress_from_rows()
        self._save_recovery_state()
        if self.downloader.running:
            self.downloader.continue_after_size_reject_without_replacement()

    def _selected_download_candidates(self) -> list[StockCandidate]:
        return [
            candidate
            for candidate in self.selected_candidates
            if candidate.candidate_id in self.download_selected_candidate_ids
        ]

    def _handle_result_card_selection_changed(self, candidate: StockCandidate, selected: bool) -> None:
        if self._is_placeholder_candidate(candidate):
            self.download_selected_candidate_ids.discard(candidate.candidate_id)
            card = self.card_by_candidate_id.get(candidate.candidate_id)
            if card:
                card.set_selected_for_download(False, emit_signal=False)
            self._sync_result_selection_controls()
            self._refresh_start_enabled()
            return
        if selected:
            self.download_selected_candidate_ids.add(candidate.candidate_id)
        else:
            self.download_selected_candidate_ids.discard(candidate.candidate_id)
        self._sync_result_selection_controls()
        self._refresh_start_enabled()

    def _on_select_all_results_clicked(self, checked: bool) -> None:
        selected = bool(checked)
        for card in self.displayed_cards:
            if self._is_placeholder_candidate(card.candidate):
                card.set_selected_for_download(False, emit_signal=False)
                self.download_selected_candidate_ids.discard(card.candidate.candidate_id)
                continue
            card.set_selected_for_download(selected, emit_signal=False)
            if selected:
                self.download_selected_candidate_ids.add(card.candidate.candidate_id)
            else:
                self.download_selected_candidate_ids.discard(card.candidate.candidate_id)
        self._sync_result_selection_controls()
        self._refresh_start_enabled()

    def _sync_result_selection_controls(self) -> None:
        candidate_ids = {
            card.candidate.candidate_id
            for card in self.displayed_cards
            if not self._is_placeholder_candidate(card.candidate)
        }
        self.download_selected_candidate_ids.intersection_update(candidate_ids)
        total = len(candidate_ids)
        selected = len(self.download_selected_candidate_ids)
        if hasattr(self, "grid_summary_label"):
            self.grid_summary_label.setText(f"Đã chọn {selected}")
        if not hasattr(self, "select_all_results_checkbox"):
            return

        self.select_all_results_checkbox.blockSignals(True)
        self.select_all_results_checkbox.setEnabled(total > 0)
        if total == 0 or selected == 0:
            self.select_all_results_checkbox.setCheckState(Qt.CheckState.Unchecked)
        elif selected == total:
            self.select_all_results_checkbox.setCheckState(Qt.CheckState.Checked)
        else:
            self.select_all_results_checkbox.setCheckState(Qt.CheckState.PartiallyChecked)
        self.select_all_results_checkbox.blockSignals(False)



    def _scroll_result_to_card(self, card: FootageCard) -> None:
        QTimer.singleShot(0, lambda card=card: follow_scroll_widget(self.grid_scroll, card, self.grid_layout.verticalSpacing()))

    def _build_placeholder_cards_from_rows(self) -> None:
        for row in self.rows:
            if row.row_id in self.card_by_source_row_id:
                continue
            card = FootageCard(self._placeholder_candidate_for_row(row))
            card.retry_requested.connect(self._retry_candidate_download)
            card.selection_changed.connect(self._handle_result_card_selection_changed)
            card.set_selected_for_download(False, emit_signal=False)
            self.displayed_cards.append(card)
            self.displayed_source_rows.add(row.row_id)
            self.card_by_source_row_id[row.row_id] = card
            self.card_by_candidate_id[card.candidate.candidate_id] = card
        self._relayout_grid()
        self._sync_result_selection_controls()

    def _placeholder_candidate_for_row(self, row: SearchInputRow) -> StockCandidate:
        return StockCandidate(
            candidate_id=f"placeholder_{row.row_id}",
            source_row_id=row.row_id,
            source_row_number=row.row_number,
            beat_id=row.beat_id,
            asset_id=row.asset_id,
            main_idea=row.main_idea,
            visual_query=row.visual_query,
            avoid=row.avoid,
            search_query=row.visual_query,
            title=row.visual_query or row.asset_id or row.beat_id or "Footage đang chờ",
            item_url="",
            item_type=row.item_type or "stock-video",
            provider=normalize_source_provider(row.provider) or DEFAULT_SOURCE_PROVIDER,
            raw_metadata={"placeholder_row_card": True},
        )

    @staticmethod
    def _is_placeholder_candidate(candidate: StockCandidate) -> bool:
        return bool(candidate.raw_metadata.get("placeholder_row_card")) or not str(candidate.item_url or "").strip()

    def _upsert_selected_candidate(self, candidate: StockCandidate) -> None:
        self.selected_candidates = [
            existing
            for existing in self.selected_candidates
            if existing.source_row_id != candidate.source_row_id
            and existing.candidate_id != candidate.candidate_id
            and not self._is_placeholder_candidate(existing)
        ]
        insert_at = len(self.selected_candidates)
        candidate_row_index = self._row_order_index(candidate.source_row_id)
        for index, existing in enumerate(self.selected_candidates):
            if self._row_order_index(existing.source_row_id) > candidate_row_index:
                insert_at = index
                break
        self.selected_candidates.insert(insert_at, candidate)

    def _insert_card_in_row_order(self, card: FootageCard) -> None:
        insert_at = len(self.displayed_cards)
        card_row_index = self._row_order_index(card.candidate.source_row_id)
        for index, existing_card in enumerate(self.displayed_cards):
            if self._row_order_index(existing_card.candidate.source_row_id) > card_row_index:
                insert_at = index
                break
        self.displayed_cards.insert(insert_at, card)

    def _row_order_index(self, row_id: str) -> int:
        for index, row in enumerate(self.rows):
            if row.row_id == row_id:
                return index
        return len(self.rows) + 1

    def _sort_displayed_cards_by_row_order(self) -> None:
        self.displayed_cards.sort(key=lambda card: self._row_order_index(card.candidate.source_row_id))

    def _restore_recovery_for_loaded_csv(self) -> None:
        """Load lại card đã chọn nếu CSV hiện tại có recovery hợp lệ."""
        if not self.csv_path:
            return
        result = load_recovery(self.csv_path, self.rows)
        if not result:
            return

        self.candidate_pools_by_row_id = result.candidate_pools_by_row_id
        self.rejected_candidate_ids_by_row_id = result.rejected_candidate_ids_by_row_id
        self.codex_session_id = result.codex_session_id
        self.runner.set_codex_session_id(self.codex_session_id)
        if result.codex_session_id:
            self._append_log(
                "INFO",
                f"Tiếp tục phiên Codex CLI cũ cho CSV này (session={result.codex_session_id}).",
            )
        if not result.candidates:
            return

        self.queue.phase = "search"
        for candidate in result.candidates:
            row = self._row_by_id(candidate.source_row_id)
            if row:
                # Giữ đúng trạng thái download đã lưu, không hạ về "Selected".
                row.status = DOWNLOADED_TO_ROW_STATUS.get(candidate.download_status, ROW_FOUND)
                row.error = ""
            self._add_candidate_card(candidate, persist=False)
            if candidate.download_status in {
                CANDIDATE_DOWNLOADED,
                CANDIDATE_DOWNLOADING,
                CANDIDATE_DOWNLOAD_ERROR,
                CANDIDATE_DOWNLOAD_STOPPED,
                CANDIDATE_REUSED,
            }:
                self.queue.set_status(
                    candidate.source_row_id,
                    self.queue.download_status_text(candidate.download_status),
                    self.queue.download_status_color(candidate.download_status),
                )
            else:
                self.queue.set_status(
                    candidate.source_row_id,
                    self.queue.row_status_text(ROW_FOUND),
                    self.queue.row_status_color(ROW_FOUND),
                )

        self._append_log(
            "SUCCESS",
            f"Đã khôi phục {len(result.candidates)} card đã chọn từ recovery: {result.path}",
        )

    def _restore_asset_cards_from_csv_paths(self) -> None:
        """Dựng card fallback từ provider/path trong CSV nếu recovery không có card cho row đó."""
        restored = 0
        for row in self.rows:
            path_text = str(row.path or "").strip()
            if not path_text:
                continue
            existing_card = self.card_by_source_row_id.get(row.row_id)
            if existing_card and not self._is_placeholder_candidate(existing_card.candidate):
                continue
            asset_path = Path(path_text)
            title = asset_path.stem or row.beat_id or "Asset đã tải"
            status = CANDIDATE_REUSED if row.status == ROW_ASSET_REUSED else CANDIDATE_DOWNLOADED
            candidate = StockCandidate(
                candidate_id=f"csv_asset_{row.row_id}",
                source_row_id=row.row_id,
                source_row_number=row.row_number,
                beat_id=row.beat_id,
                asset_id=row.asset_id,
                main_idea=row.main_idea,
                visual_query=row.visual_query,
                avoid=row.avoid,
                search_query=row.visual_query,
                title=title,
                item_url=path_text,
                item_type=row.item_type or "stock-video",
                download_status=status,
                download_filename=asset_path.name,
                provider=normalize_source_provider(row.provider) or DEFAULT_SOURCE_PROVIDER,
                path=path_text,
                raw_metadata={
                    "restored_from_csv_path": True,
                    "thumbnail_path": self._local_thumbnail_path_for_asset(asset_path),
                },
            )
            self._add_candidate_card(candidate, persist=False)
            self.queue.set_status(
                row.row_id,
                self.queue.download_status_text(candidate.download_status),
                self.queue.download_status_color(candidate.download_status),
            )
            restored += 1
        if restored:
            self._append_log("INFO", f"Đã dựng thêm {restored} card từ provider/path trong CSV.")

    def _save_recovery_state(self) -> None:
        """Lưu trạng thái card đã chọn sau mỗi thay đổi quan trọng."""
        if not self.csv_path or not self.rows:
            return
        if not self.selected_candidates and not self.candidate_pools_by_row_id:
            return
        try:
            save_recovery(
                self.csv_path,
                self.rows,
                self.selected_candidates,
                self.candidate_pools_by_row_id,
                self.rejected_candidate_ids_by_row_id,
                self.codex_session_id,
            )
        except OSError as exc:
            self._append_log("WARN", f"Không lưu được recovery state: {exc}")

    @staticmethod
    def _local_thumbnail_path_for_asset(asset_path: Path) -> str:
        thumb_dir = asset_path.parent / "thumbs"
        for suffix in (".jpg", ".jpeg", ".png", ".webp"):
            path = thumb_dir / f"{asset_path.stem}{suffix}"
            if path.is_file():
                return str(path)
        return ""

    def _ask_existing_recovery_start_mode(self) -> str:
        """Hỏi user tiếp tục từ recovery hay chạy lại từ đầu."""
        box = QMessageBox(self)
        box.setWindowTitle("Đã có card đã lưu")
        box.setIcon(QMessageBox.Icon.Question)
        box.setText("App đang có card đã chọn được khôi phục/lưu từ lần chạy trước.")
        box.setInformativeText(
            "Tiếp tục sẽ bỏ qua các row đã có card, tránh gọi AI lại. "
            "Chạy lại từ đầu sẽ xóa recovery hiện tại và tạo file mới."
        )
        continue_btn = box.addButton("Tiếp tục từ card đã lưu", QMessageBox.ButtonRole.AcceptRole)
        restart_btn = box.addButton("Chạy lại từ đầu", QMessageBox.ButtonRole.DestructiveRole)
        cancel_btn = box.addButton("Hủy", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(continue_btn)
        box.exec()
        clicked = box.clickedButton()
        if clicked == restart_btn:
            return "restart"
        if clicked == cancel_btn:
            return "cancel"
        return "continue"

    def _row_by_id(self, row_id: str) -> SearchInputRow | None:
        for row in self.rows:
            if row.row_id == row_id:
                return row
        return None

    def _asset_import_running(self) -> bool:
        return bool(self.asset_importer and self.asset_importer.running)

    def _start_asset_library_import(self) -> None:
        if self.runner.running or self.downloader.running or self.downloader.has_active_transfers():
            QMessageBox.information(self, "Tool đang bận", "Hãy chờ workflow hiện tại kết thúc trước khi import DB.")
            return
        if self._asset_import_running():
            QMessageBox.information(self, "Đang import", "Import DB đang chạy.")
            return
        if self.login_state != LOGIN_LOGGED_IN:
            QMessageBox.information(self, "Chưa xác nhận Envato", "Hãy kiểm tra đăng nhập Envato trước khi import DB.")
            return

        from dev_scripts.import_asset_library import (
            DEFAULT_CHANNELS_ROOT,
            EmbeddedAssetLibraryImporter,
        )

        channels_root = DEFAULT_CHANNELS_ROOT / "CFO Economics"
        if not channels_root.is_dir():
            QMessageBox.warning(self, "Không thấy thư mục", f"Không tìm thấy thư mục:\n{channels_root}")
            return

        confirm = QMessageBox.question(
            self,
            "Import DB asset",
            (
                "App sẽ quét footage cũ của CFO Economics, mở từng link Envato trong browser Envato, "
                "lưu thumbnail và cập nhật SQLite.\n\nBạn muốn bắt đầu?"
            ),
        )
        if confirm != QMessageBox.StandardButton.Yes:
            return

        log_path = self.run_logger.start_new_run()
        self._append_log("INFO", f"File log Import DB: {log_path}")
        self.asset_importer = EmbeddedAssetLibraryImporter(
            self.browser,
            self._append_log,
            channels_root=channels_root,
            refresh=True,
            parent=self,
        )
        self.asset_importer.progress_changed.connect(self._update_asset_import_progress)
        self.asset_importer.finished.connect(self._on_asset_library_import_finished)
        if not self.asset_importer.start():
            self.asset_importer = None
            self._refresh_start_enabled()
            return
        self._refresh_start_enabled()

    def _update_asset_import_progress(self, processed: int, total: int) -> None:
        value = int((processed / total) * 100) if total else 0
        self.progress_bar.setValue(value)
        self.progress_percent_label.setText(f"{value}%")
        self.progress_label.setText(f"Import DB: {processed} / {total}")
        self.current_label.setText("Đang xử lý: import thư viện asset")

    def _on_asset_library_import_finished(self) -> None:
        self.asset_importer = None
        self.current_label.setText("Đang xử lý: -")
        self._refresh_start_enabled()

    def _reset_rows_for_new_run(self) -> None:
        """Xoá trạng thái cũ để chạy lại từ đầu, nhưng giữ row đã có asset trong CSV.

        Nếu chỉ reset mà không đánh dấu lại, row có `path` sẽ mất trạng thái Ready
        và bị đi tìm footage lại - vừa mất thời gian vừa tốn quota provider.
        """
        for row in self.rows:
            row.status = ROW_PENDING
            row.error = ""
        apply_existing_asset_status(self.rows, self.csv_path)

    def _start_search(self) -> None:
        if not self.rows:
            QMessageBox.information(self, "Chưa có CSV", "Hãy import CSV trước khi Start.")
            return
        self.queue.phase = "search"
        recovered_candidates = list(self.selected_candidates)
        if recovered_candidates:
            start_mode = self._ask_existing_recovery_start_mode()
            if start_mode == "cancel":
                return
            if start_mode == "restart":
                clear_recovery(self.csv_path)
                recovered_candidates = []
                self.selected_candidates = []
                self.candidate_pools_by_row_id = {}
                self.rejected_candidate_ids_by_row_id = {}
                self.codex_session_id = ""
                self._clear_grid()
        else:
            self._clear_grid()
            self.candidate_pools_by_row_id = {}
            self.rejected_candidate_ids_by_row_id = {}
        if not recovered_candidates:
            self._reset_rows_for_new_run()
        self.queue.populate(self.rows)
        if not self.displayed_cards:
            self._restore_asset_cards_from_csv_paths()
        self._sync_search_progress_from_rows()
        log_path = self.run_logger.start_new_run()
        self._append_log("INFO", f"Bắt đầu log file mới: {log_path}")
        self.runner.pause_after_each_selection = self.settings.auto_download_results
        if self.runner.pause_after_each_selection:
            self._append_log("INFO", "Auto download đang bật: app sẽ download từng stock ngay sau khi chọn.")
        self.runner.set_codex_session_id(self.codex_session_id)
        self.runner.start(
            self.rows,
            recovered_candidates=recovered_candidates,
            candidate_pools_by_row_id=self.candidate_pools_by_row_id,
            rejected_candidate_ids_by_row_id=self.rejected_candidate_ids_by_row_id,
            csv_path=self.csv_path,
        )

    def _on_run_started(self) -> None:
        self._stop_requested = False
        self.start_btn.setEnabled(False)
        self.stop_btn.setEnabled(True)
        self._sync_search_progress_from_rows()
        self._refresh_start_enabled()

    def _on_run_finished(self) -> None:
        self.stop_btn.setEnabled(False)
        self._sync_search_progress_from_rows()
        self._refresh_start_enabled()
        if self._should_auto_download_after_search():
            self._append_log("INFO", "Search hoàn tất, tự động bắt đầu download kết quả.")
            QTimer.singleShot(500, self._download_results)

    def _download_results(self) -> None:
        selected_candidates = self._selected_download_candidates()
        if not selected_candidates:
            QMessageBox.information(self, "Chưa chọn result", "Hãy chọn ít nhất 1 card trong Result để download.")
            return
        if not self.csv_path:
            QMessageBox.information(self, "Chưa có CSV", "Hãy import CSV trước khi download.")
            return
        candidates_to_download = []
        skipped_envato = 0
        for candidate in selected_candidates:
            if candidate.download_status in {CANDIDATE_DOWNLOADED, CANDIDATE_REUSED}:
                continue
            if self._candidate_requires_envato_login(candidate) and self.login_state != LOGIN_LOGGED_IN:
                skipped_envato += 1
                self._append_log("ERROR", f"{candidate.beat_id}: bỏ qua download Envato vì chưa login.")
                continue
            candidates_to_download.append(candidate)
        if skipped_envato:
            self._append_log("WARN", f"Đã bỏ qua {skipped_envato} result Envato chưa login; tiếp tục với nguồn khác nếu có.")
        if not candidates_to_download:
            if skipped_envato:
                self._append_log("WARN", "Không còn result nào để download sau khi bỏ qua Envato chưa login.")
                return
            QMessageBox.information(self, "Asset đã sẵn sàng", "Tất cả result đang chọn đã có file dùng được.")
            return
        self.downloader.start(
            candidates_to_download,
            self.csv_path,
            self.download_output_dir,
        )

    def _download_candidate_then_resume_search(self, candidate: StockCandidate) -> None:
        """Bắt đầu download candidate vừa chọn rồi cho runner chạy tiếp row sau."""
        if not self.runner.is_paused_after_selection():
            return
        if not self.settings.auto_download_results:
            self.runner.resume_next_row()
            return
        if not self.csv_path:
            self._append_log("WARN", "Thiếu CSV path, bỏ qua auto download candidate hiện tại.")
            self.runner.resume_next_row()
            return
        if self._candidate_requires_envato_login(candidate) and self.login_state != LOGIN_LOGGED_IN:
            self._append_log("ERROR", f"{candidate.beat_id}: bỏ qua auto download Envato vì chưa login; tiếp tục row kế tiếp.")
            self.runner.resume_next_row()
            return
        if self.downloader.running:
            self._append_log("WARN", "Downloader đang bận, tạm dừng workflow để tránh chồng lệnh download.")
            return
        if candidate.download_status in {CANDIDATE_DOWNLOADED, CANDIDATE_REUSED}:
            self.runner.resume_next_row()
            return

        self._append_log("INFO", f"{candidate.beat_id}: auto download stock vừa chọn - {candidate.title}")
        self._auto_download_waiting_candidate_id = candidate.candidate_id
        self.downloader.start(
            [candidate],
            self.csv_path,
            self.download_output_dir,
            release_browser_after_transfer_start=True,
        )

    def _retry_candidate_download(self, candidate: StockCandidate) -> None:
        if self.runner.running or self.downloader.running:
            QMessageBox.information(self, "Tool đang bận", "Hãy chờ workflow hiện tại kết thúc trước khi tải lại.")
            return
        if not self.csv_path:
            QMessageBox.information(self, "Chưa có CSV", "Hãy import CSV trước khi tải lại.")
            return
        if self._candidate_requires_envato_login(candidate) and self.login_state != LOGIN_LOGGED_IN:
            self._append_log("ERROR", f"{candidate.beat_id}: không tải lại Envato vì chưa login.")
            return
        card = self.card_by_candidate_id.get(candidate.candidate_id)
        if card:
            card.set_retry_visible(False)
        self._append_log("INFO", f"Tải lại thủ công: {candidate.beat_id} - {candidate.title}")
        self.downloader.start(
            [candidate],
            self.csv_path,
            self.download_output_dir,
        )

    def _should_auto_download_after_search(self) -> bool:
        """Kiểm tra có nên tự động download sau khi search hoàn tất không."""
        if not self.settings.auto_download_results:
            return False
        if self.runner.pause_after_each_selection:
            return False
        if self.downloader.running:
            return False
        if not self.rows or not self.selected_candidates or not self.csv_path:
            return False
        if not any(
            candidate.download_status not in {CANDIDATE_DOWNLOADED, CANDIDATE_REUSED}
            for candidate in self.selected_candidates
        ):
            return False
        return self.runner.current_index >= len(self.rows)

    def _on_download_started(self) -> None:
        self._stop_requested = False
        self.queue.phase = "download"
        for card in self.displayed_cards:
            card.set_retry_visible(False)
        self.start_btn.setEnabled(False)
        self.download_btn.setEnabled(False)
        if hasattr(self, "import_db_btn"):
            self.import_db_btn.setEnabled(False)
        self.stop_btn.setEnabled(True)

    def _on_download_finished(self) -> None:
        self.stop_btn.setEnabled(False)
        self._show_retry_buttons_for_failed_downloads()
        self._refresh_start_enabled()
        if self.runner.is_paused_after_selection() and self._auto_download_waiting_candidate_id:
            self._auto_download_waiting_candidate_id = ""
            self._append_log("WARN", "Download chưa bắt đầu được, tiếp tục search row kế tiếp.")
            QTimer.singleShot(500, self.runner.resume_next_row)

    def _show_retry_buttons_for_failed_downloads(self) -> None:
        for candidate in self.selected_candidates:
            card = self.card_by_candidate_id.get(candidate.candidate_id)
            if card:
                card.set_retry_visible(candidate.download_status == CANDIDATE_DOWNLOAD_ERROR)

    def _update_download_progress(self, processed: int, total: int) -> None:
        if self.runner.running:
            return
        self._set_progress(processed, total, f"Download: {processed} / {total}")

    def _stop_active_workflow(self) -> None:
        self._stop_requested = True
        self.stop_btn.setEnabled(False)
        self._append_log("WARN", "Đang dừng workflow theo yêu cầu người dùng.")
        if self.runner.running or self.runner.has_active_workers():
            self.runner.stop()
        if self.downloader.running or self.downloader.has_active_transfers():
            self.downloader.stop()
        if self._asset_import_running() and self.asset_importer:
            self.asset_importer.stop()
        self._refresh_start_enabled()
        QTimer.singleShot(250, self._refresh_start_enabled)
        QTimer.singleShot(1200, self._refresh_start_enabled)
        QTimer.singleShot(3600, self._refresh_start_enabled)

    def _update_progress(self, processed: int, total: int, candidates: int) -> None:
        state_done, state_total, state_selected = self._search_progress_counts()
        total = max(total, state_total)
        processed = max(processed, state_done)
        candidates = max(candidates, state_selected)
        self._set_progress(processed, total, f"Progress: {processed} / {total} | Selected: {candidates}")

    def _sync_search_progress_from_rows(self) -> None:
        processed, total, selected = self._search_progress_counts()
        self._set_progress(processed, total, f"Progress: {processed} / {total} | Selected: {selected}")

    def _search_progress_counts(self) -> tuple[int, int, int]:
        total = len(self.rows)
        processed = sum(1 for row in self.rows if row.status in SEARCH_PROGRESS_DONE_STATUSES)
        selected = len([
            candidate
            for candidate in self.selected_candidates
            if not self._is_placeholder_candidate(candidate)
        ])
        return processed, total, selected

    def _update_queue_done_label(self) -> None:
        if not hasattr(self, "queue_done_label"):
            return
        if not self.rows:
            self.queue_done_label.setText("")
            return
        done = sum(1 for row in self.rows if str(row.path or "").strip())
        errors = sum(1 for row in self.rows if row.status in {ROW_ERROR, ROW_AI_ERROR})
        text = f"{done} / {len(self.rows)} xong"
        if errors:
            text += f" · {errors} lỗi"
        self.queue_done_label.setText(text)

    def _set_progress(self, processed: int, total: int, label: str) -> None:
        processed = max(0, min(int(processed or 0), int(total or 0))) if total else 0
        total = max(0, int(total or 0))
        value = int((processed / total) * 100) if total else 0
        self.progress_bar.setValue(value)
        self.progress_percent_label.setText(f"{value}%")
        self.progress_label.setText(label)
        self._update_queue_done_label()

    def _check_envato_login(self) -> None:
        self._set_login_state(LOGIN_CHECKING)
        current_url = self.browser.current_url()
        if "envato.com" not in current_url:
            self._pending_login_check_after_load = True
            self.browser.load_url(ENVATO_HOME_URL)
            return
        QTimer.singleShot(800, lambda: self.browser.run_javascript(CHECK_LOGIN_SCRIPT, self._handle_login_check_result))

    def _maybe_check_login_after_load(self, ok: bool) -> None:
        if not self._pending_login_check_after_load:
            return
        self._pending_login_check_after_load = False
        if not ok:
            self._set_login_state(LOGIN_NOT_LOGGED_IN)
            self._append_log("WARN", "Không load được Envato để kiểm tra login.")
            return
        # Trên macOS, gọi runJavaScript ngay trong loadFinished có thể đụng lúc
        # Chromium đang commit frame đầu tiên và làm QtWebEngine segfault.
        QTimer.singleShot(
            800,
            lambda: self.browser.run_javascript(CHECK_LOGIN_SCRIPT, self._handle_login_check_result),
        )

    def _handle_login_check_result(self, raw_result: object) -> None:
        try:
            result = json.loads(raw_result) if isinstance(raw_result, str) else {}
        except json.JSONDecodeError:
            result = {}

        if result.get("logged_in"):
            self._set_login_state(LOGIN_LOGGED_IN)
            self._append_log("SUCCESS", "Phiên Envato: đã đăng nhập.")
        elif result.get("not_logged_in"):
            self._set_login_state(LOGIN_NOT_LOGGED_IN)
            self._append_log("WARN", "Phiên Envato: chưa đăng nhập.")
        else:
            self._set_login_state(LOGIN_NOT_LOGGED_IN)
            debug = result.get("debug", {}) if isinstance(result.get("debug"), dict) else {}
            self._append_log("WARN", f"Không xác nhận được login Envato. debug={debug}")

    def _set_login_state(self, state: str) -> None:
        self.login_state = state
        dot_color = "#6f7c91"
        if state == LOGIN_LOGGED_IN:
            dot_color = "#22c55e"
            if hasattr(self, "login_status_btn"):
                self.login_status_btn.setText("✓ Envato sẵn sàng")
                self.login_status_btn.setStyleSheet(self._button_status_style("#14532d", "#4ade80"))
                self.login_status_btn.setEnabled(True)
        elif state == LOGIN_NOT_LOGGED_IN:
            dot_color = "#ef4444"
            if hasattr(self, "login_status_btn"):
                self.login_status_btn.setText("✕ Cần đăng nhập Envato")
                self.login_status_btn.setStyleSheet(self._button_status_style("#5f1f1f", "#fca5a5"))
                self.login_status_btn.setEnabled(True)
        elif state == LOGIN_CHECKING:
            dot_color = "#facc15"
            if hasattr(self, "login_status_btn"):
                self.login_status_btn.setText("Đang kiểm tra Envato...")
                self.login_status_btn.setStyleSheet(self._button_status_style("#3b2a74", "#c4b5fd"))
                self.login_status_btn.setEnabled(False)
        else:
            if hasattr(self, "login_status_btn"):
                self.login_status_btn.setText("Kiểm tra Envato")
                self.login_status_btn.setStyleSheet(self._button_status_style("#1d2a3d", "#9aa7bd"))
                self.login_status_btn.setEnabled(True)
        if hasattr(self, "envato_status_dot"):
            self.envato_status_dot.setStyleSheet(f"background:{dot_color}; border-radius:4px;")
        if hasattr(self, "envato_session_panel"):
            self.envato_session_panel.set_login_state(state)
        self._refresh_start_enabled()


    def _open_google_flow_home(self) -> None:
        self._pending_google_flow_login_check_after_load = True
        self._set_google_flow_login_state(LOGIN_CHECKING)
        self.google_flow_browser.load_url(GOOGLE_FLOW_HOME_URL)

    def _check_google_flow_login(self) -> None:
        self._set_google_flow_login_state(LOGIN_CHECKING)
        current_url = self.google_flow_browser.current_url()
        if "flow.google.com" not in current_url and "accounts.google.com" not in current_url:
            self._pending_google_flow_login_check_after_load = True
            self.google_flow_browser.load_url(GOOGLE_FLOW_HOME_URL)
            return
        QTimer.singleShot(800, lambda: self.google_flow_browser.run_javascript(GOOGLE_FLOW_CHECK_LOGIN_SCRIPT, self._handle_google_flow_login_check_result))

    def _maybe_check_google_flow_login_after_load(self, ok: bool) -> None:
        if not self._pending_google_flow_login_check_after_load:
            return
        self._pending_google_flow_login_check_after_load = False
        if not ok:
            self._set_google_flow_login_state(LOGIN_NOT_LOGGED_IN)
            self._append_log("WARN", "Không load được Google Flow để kiểm tra login.")
            return
        QTimer.singleShot(
            800,
            lambda: self.google_flow_browser.run_javascript(
                GOOGLE_FLOW_CHECK_LOGIN_SCRIPT, self._handle_google_flow_login_check_result
            ),
        )

    def _handle_google_flow_login_check_result(self, raw_result: object) -> None:
        try:
            result = json.loads(raw_result) if isinstance(raw_result, str) else {}
        except json.JSONDecodeError:
            result = {}

        if result.get("logged_in"):
            self._set_google_flow_login_state(LOGIN_LOGGED_IN)
            self._append_log("SUCCESS", "Phiên Google Flow: đã đăng nhập.")
        elif result.get("not_logged_in"):
            self._set_google_flow_login_state(LOGIN_NOT_LOGGED_IN)
            self._append_log("WARN", "Phiên Google Flow: chưa đăng nhập.")
        else:
            self._set_google_flow_login_state(LOGIN_NOT_LOGGED_IN)
            debug = result.get("debug", {}) if isinstance(result.get("debug"), dict) else {}
            self._append_log("WARN", f"Không xác nhận được login Google Flow. debug={debug}")

    def _set_google_flow_login_state(self, state: str) -> None:
        self.google_flow_login_state = state
        dot_color = "#6f7c91"
        if state == LOGIN_LOGGED_IN:
            dot_color = "#22c55e"
            if hasattr(self, "google_flow_login_status_btn"):
                self.google_flow_login_status_btn.setText("✓ Google Flow sẵn sàng")
                self.google_flow_login_status_btn.setStyleSheet(self._button_status_style("#14532d", "#4ade80"))
                self.google_flow_login_status_btn.setEnabled(True)
        elif state == LOGIN_NOT_LOGGED_IN:
            dot_color = "#ef4444"
            if hasattr(self, "google_flow_login_status_btn"):
                self.google_flow_login_status_btn.setText("✕ Cần đăng nhập Google Flow")
                self.google_flow_login_status_btn.setStyleSheet(self._button_status_style("#5f1f1f", "#fca5a5"))
                self.google_flow_login_status_btn.setEnabled(True)
        elif state == LOGIN_CHECKING:
            dot_color = "#facc15"
            if hasattr(self, "google_flow_login_status_btn"):
                self.google_flow_login_status_btn.setText("Đang kiểm tra Google Flow...")
                self.google_flow_login_status_btn.setStyleSheet(self._button_status_style("#3b2a74", "#c4b5fd"))
                self.google_flow_login_status_btn.setEnabled(False)
        else:
            if hasattr(self, "google_flow_login_status_btn"):
                self.google_flow_login_status_btn.setText("Kiểm tra Google Flow")
                self.google_flow_login_status_btn.setStyleSheet(self._button_status_style("#1d2a3d", "#9aa7bd"))
                self.google_flow_login_status_btn.setEnabled(True)
        if hasattr(self, "google_flow_status_dot"):
            self.google_flow_status_dot.setStyleSheet(f"background:{dot_color}; border-radius:4px;")
    def _open_proxy_check_page(self) -> None:
        """Load trang kiểm tra IP vào browser nhúng để user tự xác nhận proxy."""
        self._show_envato_page(load_home=False)
        self._append_log("INFO", "Đang mở trang kiểm tra proxy để kiểm tra IP của browser.")
        self.browser.load_url(PROXY_CHECK_URL)

    def _apply_settings(self, settings: AppSettings, announce: bool = True) -> None:
        proxy_text = proxy_summary(settings)
        size_limit_text = (
            f"{settings.video_max_size_mb}MB"
            if settings.video_size_limit_enabled
            else "tắt"
        )
        if settings.ai_engine == "codex_cli":
            ai_engine_text = f"Codex CLI ({settings.codex_model}, reasoning={settings.codex_reasoning_effort})"
        else:
            ai_engine_text = f"OpenAI API ({settings.openai_model})"
        self.browser.apply_settings(settings)
        if hasattr(self, "google_flow_browser"):
            self.google_flow_browser.apply_settings(settings)
        self.runner.apply_settings(settings)
        self.downloader.apply_settings(settings)
        if announce:
            self._append_log(
                "INFO",
                "Đã áp dụng Settings: "
                f"top={settings.top_results_per_query}/query, "
                f"zoom={int(settings.browser_zoom * 100)}%, "
                f"auto download={'bật' if settings.auto_download_results else 'tắt'}, "
                f"lưu DB={'bật' if settings.save_downloads_to_database else 'tắt'}, "
                f"video size limit={size_limit_text}, "
                f"AI scoring={'bật' if settings.ai_scoring_enabled else 'tắt'} qua {ai_engine_text}, "
                f"AI retry={settings.ai_retry_attempts if settings.ai_retry_enabled else 0} lần, "
                f"proxy lưu={proxy_text}.",
            )

    def _clear_grid(self) -> None:
        self.displayed_source_rows.clear()
        self.displayed_cards.clear()
        self.card_by_candidate_id.clear()
        self.card_by_source_row_id.clear()
        self.download_selected_candidate_ids.clear()
        while self.grid_layout.count():
            item = self.grid_layout.takeAt(0)
            widget = item.widget()
            if widget:
                widget.deleteLater()
        self._sync_result_selection_controls()
        self._refresh_start_enabled()

    def _request_relayout_grid(self) -> None:
        if self._grid_relayout_suspended:
            self._grid_relayout_pending = True
            return
        self._relayout_grid()

    def _relayout_grid(self) -> None:
        self._grid_relayout_pending = False
        self._sort_displayed_cards_by_row_order()
        while self.grid_layout.count():
            self.grid_layout.takeAt(0)
        viewport_width = max(1, self.grid_scroll.viewport().width())
        margins = self.grid_layout.contentsMargins()
        spacing = max(1, self.grid_layout.horizontalSpacing())
        available_width = max(1, viewport_width - margins.left() - margins.right() - 2)
        preferred_columns = 3
        min_card_width = 220
        max_card_width = 360
        columns = min(preferred_columns, max(1, (available_width + spacing) // (min_card_width + spacing)))
        card_width = (available_width - spacing * (columns - 1)) // columns
        if columns < preferred_columns and card_width > max_card_width:
            columns = max(1, (available_width + spacing) // (max_card_width + spacing))
            card_width = (available_width - spacing * (columns - 1)) // columns
        card_width = max(min_card_width, min(max_card_width, card_width))
        for index, card in enumerate(self.displayed_cards):
            card.set_card_width(card_width)
            self.grid_layout.addWidget(card, index // columns, index % columns)
        self.grid_container.setMinimumWidth(0)
        self.grid_container.resize(viewport_width, self.grid_container.height())
        self._schedule_visible_thumbnail_load()
    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if hasattr(self, "grid_layout"):
            self._request_relayout_grid()


    def _schedule_visible_thumbnail_load(self) -> None:
        if hasattr(self, "_lazy_thumbnail_timer"):
            self._lazy_thumbnail_timer.start()

    def _load_visible_card_thumbnails(self) -> None:
        if not hasattr(self, "grid_scroll"):
            return
        top = self.grid_scroll.verticalScrollBar().value()
        bottom = top + self.grid_scroll.viewport().height()
        preload = self.grid_scroll.viewport().height()
        load_top = max(0, top - preload)
        load_bottom = bottom + preload
        for card in self.displayed_cards:
            geometry = card.geometry()
            if geometry.bottom() >= load_top and geometry.top() <= load_bottom:
                card.ensure_thumbnail_loaded()

    def closeEvent(self, event) -> None:
        if getattr(self, "_close_after_stop_requested", False):
            if self._workflow_busy():
                event.ignore()
                QTimer.singleShot(500, self.close)
                return
            super().closeEvent(event)
            return

        if self.video_runner.running and not self._confirm_close_while_generating():
            event.ignore()
            return

        if self.chat_video.running and not self._confirm_close_while_muse_generating():
            event.ignore()
            return

        if not self._workflow_busy():
            super().closeEvent(event)
            return

        confirm = QMessageBox.question(
            self,
            "Tool đang chạy",
            "Workflow đang chạy. Bạn có chắc muốn đóng tool không?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if confirm != QMessageBox.StandardButton.Yes:
            event.ignore()
            return

        self._append_log("WARN", "User xác nhận đóng tool khi workflow đang chạy.")
        self._close_after_stop_requested = True
        self._stop_active_workflow()
        if self._workflow_busy():
            self._append_log("WARN", "Đang đợi tác vụ nền dừng hẳn trước khi đóng tool.")
            event.ignore()
            QTimer.singleShot(500, self.close)
            return
        event.accept()

    def _confirm_close_while_generating(self) -> bool:
        active = self.video_runner.active_count()
        queued = self.video_runner.queued_count()
        waiting = f"\nCòn {queued} video chưa tạo, lần sau mở lại CSV để tạo tiếp." if queued else ""
        if active:
            text = (
                f"Đang tạo {active} video trên Google Flow.\n\n"
                "Nếu đóng app, video đang tạo sẽ mất kết nối: credit đã bị trừ, video có thể vẫn nằm "
                "trong Gallery Flow, và lần mở CSV sau dòng đó sẽ hiện Lỗi." + waiting
                + "\n\nNên bấm Dừng và chờ video tải về xong rồi mới đóng app."
            )
        else:
            text = "Phiên tạo video VEO3 đang chạy. Các video đã tạo xong vẫn được giữ." + waiting
        box = QMessageBox(QMessageBox.Icon.Warning, "Đang tạo video VEO3", text, parent=self)
        close_btn = box.addButton("Vẫn đóng app", QMessageBox.ButtonRole.DestructiveRole)
        stay_btn = box.addButton("Ở lại", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(stay_btn)
        box.setEscapeButton(stay_btn)
        box.exec()
        if box.clickedButton() is not close_btn:
            return False
        self._append_log("WARN", f"Đóng app khi còn {active} video VEO3 đang tạo, {queued} video chờ.")
        # Giữ file hàng đợi để lần mở CSV sau được hỏi khôi phục.
        self.video_runner.shutdown()
        return True

    def _confirm_close_while_muse_generating(self) -> bool:
        active = self.chat_video.active_count()
        queued = self.chat_video.queued_count()
        text = (
            (f"Đang tạo {active} video Muse/Meta AI; đóng app thì các video đó không được tải về (vẫn nằm trong đoạn chat).\n" if active else "")
            + (f"Còn {queued} video chưa gửi, lần sau mở lại CSV để tạo tiếp." if queued else "")
        ).strip() or "Phiên tạo video Muse/Meta AI đang chạy."
        box = QMessageBox(QMessageBox.Icon.Warning, "Đang tạo video Muse/Meta AI", text, parent=self)
        close_btn = box.addButton("Vẫn đóng app", QMessageBox.ButtonRole.DestructiveRole)
        stay_btn = box.addButton("Ở lại", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(stay_btn)
        box.setEscapeButton(stay_btn)
        box.exec()
        if box.clickedButton() is not close_btn:
            return False
        self._append_log("WARN", f"Đóng app khi Muse/Meta AI còn {active} video đang tạo, {queued} video chờ.")
        self.chat_video.shutdown()
        return True

    def _workflow_busy(self) -> bool:
        return (
            self.runner.running
            or self.runner.has_active_workers()
            or self.downloader.running
            or self.downloader.has_active_transfers()
            or self._asset_import_running()
        )

    def _refresh_start_enabled(self) -> None:
        if not hasattr(self, "start_btn"):
            return
        busy = self._workflow_busy()
        stop_requested = bool(getattr(self, "_stop_requested", False))
        if not busy:
            self._stop_requested = False
            stop_requested = False
        has_csv = bool(self.rows)
        self.start_btn.setEnabled(has_csv and not busy)
        if hasattr(self, "stop_btn"):
            self.stop_btn.setEnabled(busy and not stop_requested)
        if hasattr(self, "import_db_btn"):
            self.import_db_btn.setEnabled(
                SHOW_TEMP_IMPORT_DB_BUTTON and self.login_state == LOGIN_LOGGED_IN and not busy
            )
        if hasattr(self, "download_btn"):
            self.download_btn.setEnabled(
                bool(self._selected_download_candidates())
                and self.csv_path is not None
                and not busy
            )
        if hasattr(self, "export_btn"):
            self.export_btn.setEnabled(bool(self.selected_candidates) and not busy)

    def _append_log(self, level: str, message: str) -> None:
        color = {
            "INFO": "#93c5fd",
            "SUCCESS": "#4ade80",
            "WARN": "#facc15",
            "ERROR": "#fca5a5",
        }.get(level, "#d6deee")
        now = datetime.now().strftime("%H:%M:%S")
        self.log_text.append(f"<span style='color:#9aa7bd'>{now}</span> <b style='color:{color}'>{level}</b> {message}")
        self.run_logger.write(level, message)
        self.live.log.write(level, message)

    @staticmethod
    def _candidate_requires_envato_login(candidate: StockCandidate) -> bool:
        return (normalize_source_provider(candidate.provider) or DEFAULT_SOURCE_PROVIDER) == DEFAULT_SOURCE_PROVIDER

    @staticmethod
    def _button_status_style(bg: str, fg: str) -> str:
        return (
            f"QPushButton {{ background:{bg}; color:{fg}; border:1px solid {fg}; "
            "border-radius:7px; padding:8px 12px; font-weight:700; }}"
            f"QPushButton:hover {{ background:{bg}; }}"
            "QPushButton:disabled { color:#c4b5fd; }"
        )
