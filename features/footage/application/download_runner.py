"""Workflow tự động download các result đang hiển thị trên grid."""

from __future__ import annotations

import csv
import os
from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, QTimer, Signal

from app.settings_service import AppSettings
from features.footage.domain.media_filters import check_remote_file_size
from features.footage.domain.models import (
    CANDIDATE_DOWNLOADED,
    CANDIDATE_DOWNLOADING,
    CANDIDATE_DOWNLOAD_ERROR,
    CANDIDATE_DOWNLOAD_PENDING,
    CANDIDATE_DOWNLOAD_STOPPED,
    CANDIDATE_REUSED,
    StockCandidate,
)
from features.footage.domain.source_provider import normalize_source_url, resolve_source_provider
from infrastructure.downloads.accelerated_downloader import (
    AcceleratedDownloader,
    AcceleratedDownloadRequest,
    AcceleratedDownloadProgress,
    AcceleratedDownloadResult,
    ARIA2_CONNECTIONS,
    ARIA2_SINGLE_CONNECTION,
)
from infrastructure.downloads.archive_handler import is_supported_archive, process_downloaded_archive
from features.footage.application.asset_persistence import AssetPersistence
from infrastructure.downloads.download_logger import DownloadLogger
from features.footage.application.download_utils import (
    candidate_detail_url,
    download_is_finished,
    download_original_filename,
    download_state_name,
    read_download_url,
    filename_from_url,
    float_from_result,
    format_progress_status,
    parse_json_result,
    requires_single_connection,
    set_download_path,
)
from infrastructure.downloads.direct_downloader import DirectDownloader
from infrastructure.downloads.renamer import build_download_filename
from infrastructure.browser.controller import BrowserController
from providers.stock.envato.detail_download_clicker import build_detail_download_script
from providers.stock.pexels.download_selector import select_pexels_download_url
from providers.stock.pixabay.download_selector import select_pixabay_download_url
from providers.stock.wikimedia.download_selector import select_wikimedia_download_url
from providers.stock.wikimedia.client import USER_AGENT as WIKIMEDIA_USER_AGENT
from providers.stock.dvids.download_selector import select_dvids_download_url
from infrastructure.proxy.proxy_service import active_local_http_proxy_url
from features.footage.storage.asset_library import AssetLibrary


ENGINE_ACCELERATED = "aria2c"
ENGINE_DIRECT = "direct"

PROVIDER_PEXELS = "pexels"
PROVIDER_PIXABAY = "pixabay"
PROVIDER_WIKIMEDIA = "wikimedia"
PROVIDER_DVIDS = "dvids"
DIRECT_DOWNLOAD_SELECTORS = {
    PROVIDER_PEXELS: select_pexels_download_url,
    PROVIDER_PIXABAY: select_pixabay_download_url,
    PROVIDER_WIKIMEDIA: select_wikimedia_download_url,
    PROVIDER_DVIDS: select_dvids_download_url,
}


class DownloadRunner(QObject):
    """Điều phối download tuần tự cho các candidate đã chọn."""

    progress_changed = Signal(int, int)
    candidate_status_changed = Signal(object)
    candidate_rejected_by_size = Signal(object, float, float, str)
    candidate_rejected_by_duplicate_path = Signal(object, str)
    candidate_transfer_started = Signal(object)
    candidate_download_progress = Signal(object, str)
    log_message = Signal(str, str)
    run_started = Signal()
    run_finished = Signal()

    def __init__(self, browser: BrowserController) -> None:
        super().__init__()
        self.browser = browser
        self.page_wait_ms = 3500
        self.download_timeout_ms = 45000
        self.max_retry_attempts = 2
        self.proxy_socks5_enabled = False
        self.video_size_limit_enabled = True
        self.video_max_size_mb = 100
        self.save_downloads_to_database = True

        self.candidates: list[StockCandidate] = []
        self.csv_path: Path | None = None
        self.output_dir: Path | None = None
        self.current_index = -1
        self.running = False
        self._waiting_for_page = False
        self._waiting_for_download = False
        self._active_candidate: StockCandidate | None = None
        self._active_download_filename = ""
        self._active_download_path: Path | None = None
        self._retry_counts: dict[str, int] = {}
        self._session_asset_path_keys: set[str] = set()
        self._format_menu_retry_count = 0
        self._waiting_for_replacement = False
        self._release_browser_after_transfer_start = False
        self._accelerated_downloader: AcceleratedDownloader | None = None
        self._direct_downloader: DirectDownloader | None = None
        self._detached_accelerated_downloads: dict[str, dict[str, Any]] = {}
        self._detached_direct_downloads: dict[str, dict[str, Any]] = {}
        self._detached_builtin_downloads: dict[str, dict[str, Any]] = {}
        self._download_logger = DownloadLogger()
        self._persistence = AssetPersistence(
            log_message=lambda level, message: self.log_message.emit(level, message),
            write_download_log=self._write_download_log,
            parent=self,
        )
        self._download_timeout_timer = QTimer(self)
        self._download_timeout_timer.setSingleShot(True)
        self._download_timeout_timer.timeout.connect(self._handle_download_timeout)

        self.browser.load_finished.connect(self._on_page_loaded)
        self.browser.profile.downloadRequested.connect(self._handle_download_requested)

    def apply_settings(self, settings: AppSettings) -> None:
        """Áp dụng settings dùng chung với workflow search."""
        self.page_wait_ms = int(settings.page_load_wait_seconds * 1000)
        self.proxy_socks5_enabled = settings.proxy_socks5_enabled
        self.video_size_limit_enabled = settings.video_size_limit_enabled
        self.video_max_size_mb = settings.video_max_size_mb
        self.save_downloads_to_database = settings.save_downloads_to_database

    def start(
        self,
        candidates: list[StockCandidate],
        csv_path: str | Path,
        output_dir: str | Path | None = None,
        release_browser_after_transfer_start: bool = False,
    ) -> None:
        """Bắt đầu tải toàn bộ result đang hiển thị trên grid."""
        if self.running:
            return
        if not candidates:
            self.log_message.emit("WARN", "Không có result nào để download.")
            return

        csv_file = Path(csv_path)
        self.csv_path = csv_file
        self._session_asset_path_keys = set()
        self.output_dir = (
            Path(output_dir).resolve()
            if output_dir
            else csv_file.parent / "footage"
        )
        self.output_dir.mkdir(parents=True, exist_ok=True)
        if (
            release_browser_after_transfer_start
            and self._has_detached_downloads()
            and self._download_logger.log_path
        ):
            log_path = self._download_logger.log_path
        else:
            log_path = self._download_logger.start_new_run(csv_file)
        self.candidates = list(candidates)
        self._retry_counts = {}
        for candidate in self.candidates:
            candidate.download_status = CANDIDATE_DOWNLOAD_PENDING
            candidate.download_filename = ""
            candidate.download_error = ""
        self.current_index = -1
        self.running = True
        self._waiting_for_page = False
        self._waiting_for_download = False
        self._waiting_for_replacement = False
        self._release_browser_after_transfer_start = release_browser_after_transfer_start
        self._active_candidate = None
        self._active_download_filename = ""
        self._active_download_path = None
        self._format_menu_retry_count = 0
        self.run_started.emit()
        self.log_message.emit("INFO", f"Bắt đầu download {len(self.candidates)} result vào: {self.output_dir}")
        self.log_message.emit("INFO", f"File log tải về: {log_path}")
        self._write_download_log("INFO", f"Bắt đầu download {len(self.candidates)} result vào: {self.output_dir}")
        self._process_next()

    def stop(self) -> None:
        """Dừng workflow download sau bước hiện tại."""
        if not self.running and not self._has_detached_downloads():
            return
        self.running = False
        self._waiting_for_page = False
        self._waiting_for_download = False
        self._waiting_for_replacement = False
        self._download_timeout_timer.stop()
        if self._accelerated_downloader:
            self._accelerated_downloader.cancel()
        if self._direct_downloader:
            self._direct_downloader.cancel()
        for context in list(self._detached_accelerated_downloads.values()):
            downloader = context.get("downloader")
            if isinstance(downloader, AcceleratedDownloader):
                downloader.cancel()
            candidate = context.get("candidate")
            if isinstance(candidate, StockCandidate):
                candidate.download_status = CANDIDATE_DOWNLOAD_STOPPED
                self.candidate_status_changed.emit(candidate)
        self._detached_accelerated_downloads.clear()
        for candidate_id, context in list(self._detached_direct_downloads.items()):
            downloader = context.get("downloader")
            if isinstance(downloader, DirectDownloader):
                downloader.cancel()
                downloader.wait(3000)
            candidate = context.get("candidate")
            if isinstance(candidate, StockCandidate):
                candidate.download_status = CANDIDATE_DOWNLOAD_STOPPED
                self.candidate_status_changed.emit(candidate)
            self._detached_direct_downloads.pop(candidate_id, None)
        for context in list(self._detached_builtin_downloads.values()):
            download = context.get("download")
            cancel = getattr(download, "cancel", None)
            if callable(cancel):
                cancel()
            candidate = context.get("candidate")
            if isinstance(candidate, StockCandidate):
                candidate.download_status = CANDIDATE_DOWNLOAD_STOPPED
                self.candidate_status_changed.emit(candidate)
        self._detached_builtin_downloads.clear()
        self._persistence.wait_for_thumbnail_workers()
        if self._active_candidate and self._active_candidate.download_status == CANDIDATE_DOWNLOADING:
            self._mark_candidate_download_status(CANDIDATE_DOWNLOAD_STOPPED)
        self.log_message.emit("WARN", "Đã dừng download theo yêu cầu người dùng.")
        self.run_finished.emit()

    def has_active_transfers(self) -> bool:
        """Kiểm tra còn file nào đang tải nền hay không."""
        return self._has_detached_downloads()

    def _has_detached_downloads(self) -> bool:
        return bool(
            self._detached_accelerated_downloads
            or self._detached_direct_downloads
            or self._detached_builtin_downloads
        )

    def _process_next(self) -> None:
        if not self.running:
            return

        self.current_index += 1
        if self.current_index >= len(self.candidates):
            self.running = False
            self.progress_changed.emit(len(self.candidates), len(self.candidates))
            self.log_message.emit("SUCCESS", "Hoàn tất download results.")
            self.run_finished.emit()
            return

        self._active_candidate = self.candidates[self.current_index]
        self._waiting_for_download = False
        self._active_download_filename = ""
        self._active_download_path = None
        self._waiting_for_replacement = False
        if self.save_downloads_to_database and self._try_reuse_existing_asset(self._active_candidate):
            self.progress_changed.emit(self.current_index + 1, len(self.candidates))
            QTimer.singleShot(200, self._process_next)
            return
        if self._waiting_for_replacement:
            return
        self._mark_candidate_download_status(CANDIDATE_DOWNLOADING)
        self.progress_changed.emit(self.current_index, len(self.candidates))
        self._start_active_download_attempt()

    def _try_reuse_existing_asset(self, candidate: StockCandidate) -> bool:
        if not self.csv_path:
            return False
        source_url = normalize_source_url(candidate.item_url)
        source_provider = resolve_source_provider(candidate, source_url)
        if not source_provider or not source_url:
            return False

        try:
            library = AssetLibrary()
            try:
                record = library.find_by_source(source_provider, source_url)
            finally:
                library.close()
        except Exception as exc:
            self.log_message.emit("WARN", f"{candidate.beat_id}: không kiểm tra được asset DB: {exc}")
            return False

        if record is None:
            return False

        if not record.absolute_path.is_file():
            self.log_message.emit(
                "WARN",
                f"{candidate.beat_id}: DB có asset nhưng file không tồn tại, tải lại: {record.relative_path}",
            )
            self._write_download_log(
                "WARN",
                f"{candidate.beat_id}: asset_db_path_missing | provider={source_provider} | "
                f"url={source_url} | path={record.absolute_path}",
            )
            return False

        if self._asset_path_already_used_by_other_row(candidate, record.absolute_path):
            self._reject_current_by_duplicate_path(record.absolute_path)
            return False

        candidate.provider = record.source_provider
        # CSV nhận đường dẫn TUYỆT ĐỐI; DB vẫn giữ relative_path như cũ.
        candidate.path = str(record.absolute_path)
        candidate.download_filename = record.file_name
        candidate.download_status = CANDIDATE_REUSED
        candidate.download_error = ""
        self._persistence.write_candidate_usage_to_csv(candidate, self.csv_path)
        self._remember_used_asset_path(record.absolute_path)
        self.log_message.emit("SUCCESS", f"{candidate.beat_id}: reused asset từ DB -> {record.relative_path}")
        self._write_download_log(
            "INFO",
            f"{candidate.beat_id}: reused_from_asset_db | provider={record.source_provider} | "
            f"path={record.relative_path} | url={source_url}",
        )
        self.candidate_status_changed.emit(candidate)
        return True

    def _start_active_download_attempt(self) -> None:
        if not self.running or not self._active_candidate:
            return
        provider = self._active_source_provider(self._active_candidate)
        if provider in DIRECT_DOWNLOAD_SELECTORS:
            self._start_direct_provider_download_attempt(provider)
            return
        url = candidate_detail_url(self._active_candidate)
        self._format_menu_retry_count = 0
        retry_count = self._retry_counts.get(self._active_candidate.candidate_id, 0)
        attempt = retry_count + 1
        total_attempts = self.max_retry_attempts + 1
        self.log_message.emit(
            "INFO",
            f"Tải {self.current_index + 1}/{len(self.candidates)}: "
            f"{self._active_candidate.beat_id} - {self._active_candidate.title} "
            f"(lần thử {attempt}/{total_attempts})",
        )
        self._waiting_for_page = True
        self.browser.load_url(url)

    def _start_direct_provider_download_attempt(self, provider: str) -> None:
        candidate = self._active_candidate
        if not candidate or not self.output_dir:
            return

        select_url = DIRECT_DOWNLOAD_SELECTORS[provider]
        download_url = select_url(candidate)
        if not download_url:
            self._handle_current_error(f"Không lấy được direct download URL từ {provider} candidate.")
            return

        if self._reject_by_size_if_needed(candidate, download_url, provider):
            return

        original_filename = (
            candidate.title
            if provider == PROVIDER_WIKIMEDIA and "." in candidate.title
            else filename_from_url(download_url, candidate.item_type)
        )
        final_filename = build_download_filename(candidate.beat_id, original_filename, self.output_dir)
        self._active_download_filename = final_filename
        self._active_download_path = self.output_dir / final_filename
        self._waiting_for_download = True

        self.log_message.emit("INFO", f"{candidate.beat_id}: {provider} tải trực tiếp -> {final_filename}")
        if self._try_start_accelerated_url(download_url, final_filename):
            return
        self._start_direct_download(download_url, final_filename)

    def _reject_by_size_if_needed(self, candidate: StockCandidate, download_url: str, provider: str) -> bool:
        if candidate.item_type != "stock-video" or not self.video_size_limit_enabled:
            return False
        try:
            size_mb = check_remote_file_size(download_url)
        except Exception as exc:
            self.log_message.emit("WARN", f"{candidate.beat_id}: không kiểm tra được dung lượng {provider}: {exc}")
            return False
        if size_mb is None:
            return False
        candidate.file_size_mb = size_mb
        candidate.raw_metadata["download_file_size_mb"] = size_mb
        if size_mb <= float(self.video_max_size_mb):
            return False
        self._reject_current_by_size(
            {
                "rejected_by_size": True,
                "file_size_mb": size_mb,
                "max_size_mb": self.video_max_size_mb,
                "selected_format": f"{provider}_direct",
            }
        )
        return True

    def _try_start_accelerated_url(self, download_url: str, final_filename: str) -> bool:
        if not self._active_candidate or not self.output_dir:
            return False
        if self._active_source_provider(self._active_candidate) == PROVIDER_WIKIMEDIA:
            # Wikimedia giới hạn tải dồn; DirectDownloader có throttle + retry 429 riêng.
            return False

        downloader = AcceleratedDownloader(logger=self._download_logger, parent=self)
        if not downloader.is_available():
            self.log_message.emit("WARN", f"{self._active_candidate.beat_id}: aria2c chưa có, dùng direct downloader.")
            self._write_download_log("WARN", f"{self._active_candidate.beat_id}: aria2c_not_found, chuyển sang direct downloader.")
            return False

        proxy_url = active_local_http_proxy_url()
        if self.proxy_socks5_enabled and not proxy_url:
            self._handle_current_error("Proxy đang bật nhưng không thấy local bridge, bỏ qua direct download để tránh lệch IP.", level="WARN")
            return True

        request = AcceleratedDownloadRequest(
            beat=self._active_candidate.beat_id,
            title=self._active_candidate.title,
            url=download_url,
            output_dir=self.output_dir,
            filename=final_filename,
            detail_url=candidate_detail_url(self._active_candidate),
            proxy_url=proxy_url,
            user_agent=self._direct_download_user_agent(),
            max_connections=(
                ARIA2_SINGLE_CONNECTION
                if requires_single_connection(download_url)
                else ARIA2_CONNECTIONS
            ),
        )
        active_candidate = self._active_candidate
        active_path = self.output_dir / final_filename
        downloader.progress.connect(lambda message: self.log_message.emit("INFO", message))
        downloader.progress_detail.connect(
            lambda progress, candidate=active_candidate: self._handle_accelerated_progress(candidate, progress)
        )
        if self._release_browser_after_transfer_start and active_candidate:
            downloader.finished.connect(
                lambda result, candidate_id=active_candidate.candidate_id: self._handle_detached_transfer_finished(
                    candidate_id,
                    result,
                    self._detached_accelerated_downloads,
                    "aria2c tải thất bại",
                    ENGINE_ACCELERATED,
                )
            )
        else:
            downloader.finished.connect(
                lambda result: self._handle_active_transfer_finished(
                    result, "aria2c tải thất bại", ENGINE_ACCELERATED
                )
            )
        started, reason = downloader.start(request)
        if not started:
            self.log_message.emit("WARN", f"{self._active_candidate.beat_id}: aria2c không start được ({reason}), dùng direct downloader.")
            self._write_download_log("WARN", f"{self._active_candidate.beat_id}: aria2c không khởi động được: {reason}; chuyển sang direct downloader.")
            return False

        if self._release_browser_after_transfer_start and active_candidate:
            self._detached_accelerated_downloads[active_candidate.candidate_id] = {
                "downloader": downloader,
                "candidate": active_candidate,
                "output_dir": self.output_dir,
                "path": active_path,
                "filename": final_filename,
                "csv_path": self.csv_path,
            }
        else:
            self._accelerated_downloader = downloader
        self.log_message.emit(
            "INFO",
            f"{self._active_candidate.beat_id}: tải tăng tốc | engine=aria2c | "
            f"conn={request.max_connections} | proxy={'on' if proxy_url else 'off'} | file={final_filename}",
        )
        self._notify_transfer_started()
        return True

    def _start_direct_download(self, download_url: str, final_filename: str) -> None:
        if not self._active_candidate or not self.output_dir:
            return
        proxy_url = active_local_http_proxy_url()
        if self.proxy_socks5_enabled and not proxy_url:
            self._handle_current_error("Proxy đang bật nhưng không thấy local bridge, bỏ qua direct download để tránh lệch IP.", level="WARN")
            return

        request = AcceleratedDownloadRequest(
            beat=self._active_candidate.beat_id,
            title=self._active_candidate.title,
            url=download_url,
            output_dir=self.output_dir,
            filename=final_filename,
            detail_url=candidate_detail_url(self._active_candidate),
            proxy_url=proxy_url,
            user_agent=self._direct_download_user_agent(),
            max_connections=(
                ARIA2_SINGLE_CONNECTION
                if requires_single_connection(download_url)
                else ARIA2_CONNECTIONS
            ),
        )
        active_candidate = self._active_candidate
        active_path = self.output_dir / final_filename
        downloader = DirectDownloader(request, logger=self._download_logger, parent=self)
        downloader.progress.connect(lambda message: self.log_message.emit("INFO", message))
        downloader.progress_detail.connect(
            lambda progress, candidate=active_candidate: self._handle_accelerated_progress(candidate, progress)
        )
        if self._release_browser_after_transfer_start and active_candidate:
            downloader.download_finished.connect(
                lambda result, candidate_id=active_candidate.candidate_id: self._handle_detached_transfer_finished(
                    candidate_id,
                    result,
                    self._detached_direct_downloads,
                    "tải trực tiếp thất bại",
                    ENGINE_DIRECT,
                )
            )
            self._detached_direct_downloads[active_candidate.candidate_id] = {
                "downloader": downloader,
                "candidate": active_candidate,
                "output_dir": self.output_dir,
                "path": active_path,
                "filename": final_filename,
                "csv_path": self.csv_path,
            }
        else:
            downloader.download_finished.connect(
                lambda result: self._handle_active_transfer_finished(
                result, "tải trực tiếp thất bại", ENGINE_DIRECT
            )
            )
            self._direct_downloader = downloader
        downloader.start()
        self.log_message.emit(
            "INFO",
            f"{self._active_candidate.beat_id}: tải trực tiếp | engine=urllib | "
            f"proxy={'on' if proxy_url else 'off'} | file={final_filename}",
        )
        self._notify_transfer_started()

    def _direct_download_user_agent(self) -> str:
        if self._active_candidate and self._active_source_provider(self._active_candidate) == PROVIDER_WIKIMEDIA:
            return WIKIMEDIA_USER_AGENT
        return self._browser_user_agent()

    def _on_page_loaded(self, ok: bool) -> None:
        if not self.running or not self._waiting_for_page:
            return
        self._waiting_for_page = False
        if not ok:
            self._fail_current("Trang Envato load thất bại.")
            return
        QTimer.singleShot(self.page_wait_ms, self._try_click_download)

    def _try_click_download(self) -> None:
        if not self.running or not self._active_candidate:
            return

        max_size = self.video_max_size_mb if self.video_size_limit_enabled else None
        script = build_detail_download_script(max_size)
        self.browser.run_javascript(script, self._handle_click_result)

    def _handle_click_result(self, raw_result: object) -> None:
        if not self.running or not self._active_candidate:
            return

        result = parse_json_result(raw_result)
        self._remember_download_format_metadata(result)
        if result.get("rejected_by_size"):
            self._reject_current_by_size(result)
            return

        if result.get("clicked"):
            self._waiting_for_download = True
            self._download_timeout_timer.start(self.download_timeout_ms)
            mode = str(result.get("mode") or "detail_download")
            current_format = str(result.get("current_format") or "").strip()
            selected_format = str(result.get("selected_format") or "").strip()
            format_log = selected_format or current_format or "-"
            self.log_message.emit(
                "SUCCESS",
                f"{self._active_candidate.beat_id}: detail download mode={mode}, format={format_log}; đang chờ file tải về.",
            )
            return

        mode = str(result.get("mode") or "")
        pending_action = str(result.get("pending_action") or "")
        if mode == "detail_open_format_menu" and pending_action == "select_1080_format":
            self._format_menu_retry_count += 1
            if self._format_menu_retry_count <= 6:
                current_format = str(result.get("current_format") or "").strip()
                self.log_message.emit(
                    "INFO",
                    f"{self._active_candidate.beat_id}: đã mở menu format, đang chọn 1080P "
                    f"(lần {self._format_menu_retry_count}/6, format hiện tại={current_format or '-'}).",
                )
                QTimer.singleShot(700, self._try_click_download)
                return
            self._fail_current("Không tìm thấy option 1080P trong menu format download.")
            return

        reason = str(result.get("reason") or "unknown")
        self._fail_current(f"Không click được download trên trang detail. reason={reason}")

    def replace_active_candidate_after_size_reject(self, candidate: StockCandidate) -> bool:
        """Thay candidate đang download bằng candidate mới sau khi candidate cũ vượt size."""
        if not self.running or not self._waiting_for_replacement or self.current_index < 0:
            return False
        if self.current_index >= len(self.candidates):
            return False
        self.candidates[self.current_index] = candidate
        self._active_candidate = candidate
        self._waiting_for_replacement = False
        candidate.download_status = CANDIDATE_DOWNLOAD_PENDING
        candidate.download_filename = ""
        candidate.download_error = ""
        self.candidate_status_changed.emit(candidate)
        self.log_message.emit("INFO", f"{candidate.beat_id}: chọn lại candidate mới để download - {candidate.title}")
        QTimer.singleShot(500, self._start_active_download_attempt)
        return True

    def continue_after_size_reject_without_replacement(self) -> None:
        """Bỏ qua candidate hiện tại khi không còn candidate thay thế."""
        if not self.running or not self._waiting_for_replacement:
            return
        self._waiting_for_replacement = False
        self._advance_after_final_error()

    def _reject_current_by_size(self, result: dict[str, Any]) -> None:
        candidate = self._active_candidate
        if not candidate:
            return
        actual_mb = float_from_result(result.get("file_size_mb"))
        max_mb = float_from_result(result.get("max_size_mb")) or float(self.video_max_size_mb)
        selected_format = str(result.get("selected_format") or "").strip()
        message = (
            f"File 1080P vượt giới hạn dung lượng: {actual_mb:.1f} MB > {max_mb:.1f} MB. "
            "Đang chọn lại candidate khác."
        )
        self._waiting_for_download = False
        self._waiting_for_page = False
        self._waiting_for_replacement = True
        self._download_timeout_timer.stop()
        self._mark_candidate_download_status(CANDIDATE_DOWNLOAD_ERROR, error=message)
        self.log_message.emit("WARN", f"{candidate.beat_id}: {message}")
        self._write_download_log(
            "WARN",
            f"{candidate.beat_id}: rejected_by_size | size={actual_mb:.3f}MB | "
            f"limit={max_mb:.3f}MB | format={selected_format} | url={candidate_detail_url(candidate)}",
        )
        self.candidate_rejected_by_size.emit(candidate, actual_mb, max_mb, selected_format)

    def _reject_current_by_duplicate_path(self, path: object) -> None:
        candidate = self._active_candidate
        if not candidate:
            return
        path_text = str(path or str())
        message = "Asset path đã được dùng bởi beat khác. Đang chọn lại candidate khác."
        self._waiting_for_download = False
        self._waiting_for_page = False
        self._waiting_for_replacement = True
        self._download_timeout_timer.stop()
        self._mark_candidate_download_status(CANDIDATE_DOWNLOAD_ERROR, error=message)
        self.log_message.emit("WARN", f"{candidate.beat_id}: {message} path={path_text}")
        self._write_download_log("WARN", f"{candidate.beat_id}: rejected_by_duplicate_path | path={path_text}")
        self.candidate_rejected_by_duplicate_path.emit(candidate, path_text)

    def _asset_path_already_used_by_other_row(self, candidate: StockCandidate, path: object) -> bool:
        key = self._asset_path_key(path)
        if not key or not self.csv_path:
            return False
        used_keys = self._used_asset_path_keys_from_csv(candidate)
        used_keys.update(self._session_asset_path_keys)
        return key in used_keys

    def _used_asset_path_keys_from_csv(self, candidate: StockCandidate) -> set[str]:
        csv_path = self.csv_path
        if not csv_path or not csv_path.is_file():
            return set()
        keys: set[str] = set()
        clean_beat = str(candidate.beat_id or str()).strip()
        try:
            with csv_path.open("r", encoding="utf-8-sig", newline=str()) as handle:
                reader = csv.DictReader(handle)
                for row_number, row in enumerate(reader, start=2):
                    if row_number == candidate.source_row_number:
                        continue
                    if clean_beat and str(row.get("beat_id") or str()).strip() == clean_beat:
                        continue
                    key = self._asset_path_key(row.get("path"))
                    if key:
                        keys.add(key)
        except Exception:
            return set()
        return keys

    def _remember_used_asset_path(self, path: object) -> None:
        key = self._asset_path_key(path)
        if key:
            self._session_asset_path_keys.add(key)

    def _asset_path_key(self, path: object) -> str:
        text = str(path or str()).strip().strip(chr(34))
        if not text:
            return str()
        raw_path = Path(text)
        if not raw_path.is_absolute() and self.csv_path:
            raw_path = self.csv_path.resolve().parent.parent / raw_path
        normalized = os.path.normpath(os.path.abspath(os.fspath(raw_path)))
        return os.path.normcase(normalized).casefold()

    def _remember_download_format_metadata(self, result: dict[str, Any]) -> None:
        if not self._active_candidate:
            return
        detail_metadata = result.get("detail_metadata")
        if isinstance(detail_metadata, dict):
            self._active_candidate.raw_metadata["detail_metadata"] = detail_metadata
            detail_title = str(detail_metadata.get("title") or "").strip()
            if detail_title:
                self._active_candidate.title = detail_title
        selected_format = str(result.get("selected_format") or "").strip()
        size_mb = float_from_result(result.get("file_size_mb"))
        if selected_format:
            self._active_candidate.selected_format = selected_format
            self._active_candidate.raw_metadata["download_selected_format"] = selected_format
        if size_mb > 0:
            self._active_candidate.file_size_mb = size_mb
            self._active_candidate.raw_metadata["download_file_size_mb"] = size_mb


    def _handle_download_requested(self, download: object) -> None:
        if not self.running or not self._waiting_for_download or not self._active_candidate or not self.output_dir:
            return

        self._download_timeout_timer.stop()
        original_filename = download_original_filename(download)
        final_filename = build_download_filename(self._active_candidate.beat_id, original_filename, self.output_dir)
        self._active_download_filename = final_filename
        self._active_download_path = self.output_dir / final_filename

        if self._try_start_accelerated_download(download, final_filename):
            return

        self._accept_builtin_download(download, final_filename)

    def _try_start_accelerated_download(self, download: object, final_filename: str) -> bool:
        """Thử chuyển download request sang aria2c."""
        if not self._active_candidate or not self.output_dir:
            return False

        download_url = read_download_url(download)
        if not download_url:
            self._write_download_log("WARN", f"{self._active_candidate.beat_id}: không lấy được download URL, dùng built-in downloader.")
            return False

        downloader = AcceleratedDownloader(logger=self._download_logger, parent=self)
        if not downloader.is_available():
            self.log_message.emit("WARN", f"{self._active_candidate.beat_id}: aria2c chưa có, fallback built-in downloader.")
            self._write_download_log("WARN", f"{self._active_candidate.beat_id}: aria2c_not_found, chuyển sang built-in downloader.")
            return False

        proxy_url = active_local_http_proxy_url()
        if self.proxy_socks5_enabled and not proxy_url:
            self.log_message.emit(
                "WARN",
                f"{self._active_candidate.beat_id}: proxy đang bật nhưng không thấy local bridge, fallback built-in để tránh lệch IP.",
            )
            self._write_download_log(
                "WARN",
                f"{self._active_candidate.beat_id}: proxy đang bật nhưng thiếu local bridge; chuyển sang built-in downloader.",
            )
            return False

        request = AcceleratedDownloadRequest(
            beat=self._active_candidate.beat_id,
            title=self._active_candidate.title,
            url=download_url,
            output_dir=self.output_dir,
            filename=final_filename,
            detail_url=candidate_detail_url(self._active_candidate),
            proxy_url=proxy_url,
            user_agent=self._browser_user_agent(),
            max_connections=(
                ARIA2_SINGLE_CONNECTION
                if requires_single_connection(download_url)
                else ARIA2_CONNECTIONS
            ),
        )
        active_candidate = self._active_candidate
        active_path = self.output_dir / final_filename
        downloader.progress.connect(lambda message: self.log_message.emit("INFO", message))
        downloader.progress_detail.connect(
            lambda progress, candidate=active_candidate: self._handle_accelerated_progress(candidate, progress)
        )
        if self._release_browser_after_transfer_start and active_candidate:
            downloader.finished.connect(
                lambda result, candidate_id=active_candidate.candidate_id: self._handle_detached_transfer_finished(
                    candidate_id,
                    result,
                    self._detached_accelerated_downloads,
                    "aria2c tải thất bại",
                    ENGINE_ACCELERATED,
                )
            )
        else:
            downloader.finished.connect(
                lambda result: self._handle_active_transfer_finished(
                    result, "aria2c tải thất bại", ENGINE_ACCELERATED
                )
            )
        started, reason = downloader.start(request)
        if not started:
            self.log_message.emit("WARN", f"{self._active_candidate.beat_id}: aria2c không start được ({reason}), fallback built-in downloader.")
            self._write_download_log("WARN", f"{self._active_candidate.beat_id}: aria2c không khởi động được: {reason}; chuyển sang built-in downloader.")
            return False

        cancel = getattr(download, "cancel", None)
        if callable(cancel):
            cancel()
        else:
            self.log_message.emit("WARN", f"{self._active_candidate.beat_id}: Qt download request không hỗ trợ cancel, fallback built-in.")
            downloader.cancel()
            return False

        if self._release_browser_after_transfer_start and active_candidate:
            self._detached_accelerated_downloads[active_candidate.candidate_id] = {
                "downloader": downloader,
                "candidate": active_candidate,
                "output_dir": self.output_dir,
                "path": active_path,
                "filename": final_filename,
                "csv_path": self.csv_path,
            }
        else:
            self._accelerated_downloader = downloader
        self.log_message.emit(
            "INFO",
            f"{self._active_candidate.beat_id}: tải tăng tốc | engine=aria2c | "
            f"conn={request.max_connections} | proxy={'on' if proxy_url else 'off'} | file={final_filename}",
        )
        self._notify_transfer_started()
        return True

    def _accept_builtin_download(self, download: object, final_filename: str) -> None:
        if not self.output_dir:
            return
        set_download_path(download, self.output_dir, final_filename)
        download.accept()
        beat = self._active_candidate.beat_id if self._active_candidate else "-"
        self.log_message.emit("INFO", f"{beat}: bắt đầu tải -> {final_filename}")
        self._write_download_log("INFO", f"{beat}: bắt đầu tải built-in -> {final_filename}")

        if self._release_browser_after_transfer_start and self._active_candidate:
            self._detached_builtin_downloads[self._active_candidate.candidate_id] = {
                "download": download,
                "candidate": self._active_candidate,
                "output_dir": self.output_dir,
                "path": self.output_dir / final_filename,
                "filename": final_filename,
                "last_bytes": 0,
                "csv_path": self.csv_path,
            }
            self._connect_download_finished(download, self._active_candidate.candidate_id)
        else:
            self._connect_download_finished(download)
        self._notify_transfer_started()

    def _notify_transfer_started(self) -> None:
        """Báo UI rằng file đã thật sự bắt đầu tải, browser có thể dùng tiếp."""
        candidate = self._active_candidate
        if not candidate:
            return
        candidate.download_status = CANDIDATE_DOWNLOADING
        self.candidate_status_changed.emit(candidate)
        self.candidate_transfer_started.emit(candidate)
        if not self._release_browser_after_transfer_start:
            return
        self._waiting_for_download = False
        self._waiting_for_page = False
        self._download_timeout_timer.stop()
        self.progress_changed.emit(self.current_index + 1, len(self.candidates))
        self.running = False
        self._active_candidate = None
        self._active_download_filename = ""
        self._active_download_path = None
        self.run_finished.emit()

    def _handle_accelerated_progress(
        self,
        candidate: StockCandidate | None,
        progress: object,
    ) -> None:
        if not candidate or not isinstance(progress, AcceleratedDownloadProgress):
            return
        status_text = format_progress_status(progress)
        if status_text:
            self.candidate_download_progress.emit(candidate, status_text)

    def _handle_detached_transfer_finished(
        self,
        candidate_id: str,
        result: object,
        detached_downloads: dict[str, dict[str, Any]],
        failure_message: str,
        engine: str,
    ) -> None:
        """Xử lý kết quả của 1 transfer chạy nền (browser đã chuyển sang row khác)."""
        context = detached_downloads.pop(candidate_id, None)
        if not context:
            return
        self._clear_finished_downloader(engine)
        candidate = context["candidate"]
        if isinstance(candidate, StockCandidate) and candidate.download_status == CANDIDATE_DOWNLOAD_STOPPED:
            return
        if isinstance(result, AcceleratedDownloadResult) and result.success:
            self.log_message.emit("SUCCESS", result.message)
            self._mark_detached_candidate_downloaded(
                candidate,
                context["filename"],
                context["path"],
                context["output_dir"],
                context.get("csv_path"),
            )
            return
        message = result.message if isinstance(result, AcceleratedDownloadResult) else failure_message
        self._mark_detached_candidate_error(candidate, message)

    def _handle_active_transfer_finished(self, result: object, failure_message: str, engine: str) -> None:
        """Xử lý kết quả của transfer đang chạy đồng bộ (workflow còn đang chờ file này)."""
        if not self.running or not self._waiting_for_download:
            return
        self._clear_finished_downloader(engine)
        self._waiting_for_download = False

        if isinstance(result, AcceleratedDownloadResult) and result.success:
            self.log_message.emit("SUCCESS", result.message)
            self._handle_completed_download_file()
            if self._active_candidate and self._active_candidate.download_status == CANDIDATE_DOWNLOADED:
                self._advance_after_current()
            return

        message = result.message if isinstance(result, AcceleratedDownloadResult) else failure_message
        self._handle_current_error(message)

    def _clear_finished_downloader(self, engine: str) -> None:
        """Chỉ xoá tham chiếu đúng engine vừa xong; engine còn lại có thể đang chạy nền."""
        if engine == ENGINE_ACCELERATED:
            self._accelerated_downloader = None
        elif engine == ENGINE_DIRECT:
            self._direct_downloader = None

    def _connect_download_finished(self, download: object, candidate_id: str = "") -> None:
        """Nối signal kết thúc của Qt download; `candidate_id` rỗng nghĩa là transfer đồng bộ."""

        def on_finished(*_args, download=download, candidate_id=candidate_id) -> None:
            if candidate_id:
                self._maybe_finish_detached_download(download, candidate_id)
            else:
                self._maybe_finish_download(download)

        for signal_name in ("isFinishedChanged", "stateChanged"):
            signal = getattr(download, signal_name, None)
            if signal is not None:
                signal.connect(on_finished)
                return

        QTimer.singleShot(3000, on_finished)

    def _maybe_finish_download(self, download: object) -> None:
        if not self.running or not self._waiting_for_download:
            return

        is_finished = download_is_finished(download)
        if not is_finished:
            return

        self._waiting_for_download = False
        state_name = download_state_name(download)
        if "completed" in state_name.lower() or state_name in {"2", "DownloadCompleted"}:
            self._handle_completed_download_file()
        else:
            self._handle_current_error(f"Download kết thúc với state={state_name}", level="WARN")
            return

        if self._active_candidate and self._active_candidate.download_status == CANDIDATE_DOWNLOADING:
            return
        if self._active_candidate and self._active_candidate.download_status == CANDIDATE_DOWNLOAD_ERROR:
            self._advance_after_final_error()
            return

        self._advance_after_current()

    def _maybe_finish_detached_download(self, download: object, candidate_id: str) -> None:
        context = self._detached_builtin_downloads.get(candidate_id)
        if not context:
            return
        if not download_is_finished(download):
            return

        self._detached_builtin_downloads.pop(candidate_id, None)
        candidate = context["candidate"]
        state_name = download_state_name(download)
        if "completed" in state_name.lower() or state_name in {"2", "DownloadCompleted"}:
            self._mark_detached_candidate_downloaded(
                candidate,
                context["filename"],
                context["path"],
                context["output_dir"],
                context.get("csv_path"),
            )
        else:
            self._mark_detached_candidate_error(candidate, f"Download kết thúc với state={state_name}")

    def _handle_download_timeout(self) -> None:
        if not self.running or not self._waiting_for_download:
            return
        self._handle_current_error("Đã click download nhưng không nhận được file download trong thời gian chờ.")

    def _fail_current(self, message: str) -> None:
        self._handle_current_error(message)

    def _handle_current_error(self, message: str, level: str = "ERROR") -> None:
        candidate = self._active_candidate
        beat = candidate.beat_id if candidate else "-"
        self._waiting_for_download = False
        self._waiting_for_page = False
        self._download_timeout_timer.stop()
        if candidate and self._can_retry(candidate):
            retry_count = self._retry_counts.get(candidate.candidate_id, 0) + 1
            self._retry_counts[candidate.candidate_id] = retry_count
            self.log_message.emit("WARN", f"{beat}: {message} Thử lại download lần {retry_count}/{self.max_retry_attempts}.")
            self._active_download_filename = ""
            self._active_download_path = None
            self._mark_candidate_download_status(CANDIDATE_DOWNLOADING)
            QTimer.singleShot(1000, self._start_active_download_attempt)
            return

        self._mark_candidate_download_status(CANDIDATE_DOWNLOAD_ERROR, error=message)
        self.log_message.emit(level, f"{beat}: {message}")
        self._advance_after_final_error()

    def _can_retry(self, candidate: StockCandidate) -> bool:
        return self._retry_counts.get(candidate.candidate_id, 0) < self.max_retry_attempts

    def _advance_after_current(self) -> None:
        self.progress_changed.emit(self.current_index + 1, len(self.candidates))
        QTimer.singleShot(500, self._process_next)

    def _advance_after_final_error(self) -> None:
        self.progress_changed.emit(self.current_index + 1, len(self.candidates))
        QTimer.singleShot(500, self._process_next)



    def _browser_user_agent(self) -> str:
        member = getattr(self.browser.profile, "httpUserAgent", None)
        if callable(member):
            return str(member() or "").strip()
        return ""

    def _write_download_log(self, level: str, message: str) -> None:
        self._download_logger.write(level, message)





    @staticmethod
    def _active_source_provider(candidate: StockCandidate) -> str:
        source_url = normalize_source_url(candidate.item_url)
        return resolve_source_provider(candidate, source_url)



    def _handle_completed_download_file(self) -> None:
        if not self._active_candidate or not self.output_dir or not self._active_download_path:
            return

        if is_supported_archive(self._active_download_path):
            self._process_completed_archive()
            return

        self._persistence.register_downloaded_asset(
            self._active_candidate,
            [self._active_download_path],
            self.csv_path,
            save_to_database=self.save_downloads_to_database,
        )
        self._remember_used_asset_path(self._active_download_path)
        self._mark_candidate_download_status(CANDIDATE_DOWNLOADED, filename=self._active_download_filename)
        self.log_message.emit("SUCCESS", f"{self._active_candidate.beat_id}: đã lưu file {self._active_download_filename}")

    def _process_completed_archive(self) -> None:
        if not self._active_candidate or not self.output_dir or not self._active_download_path:
            return

        archive_path = self._active_download_path
        if not archive_path.is_file():
            self._handle_current_error(f"Chưa thấy file nén để giải nén: {archive_path.name}", level="WARN")
            return

        try:
            result = process_downloaded_archive(archive_path, self._active_candidate.beat_id, self.output_dir)
        except Exception as exc:
            self._handle_current_error(f"Lỗi giải nén file {archive_path.name}: {exc}")
            return

        if result.video_count:
            names = ", ".join(path.name for path in (result.output_files or []))
            self._persistence.register_downloaded_asset(
                self._active_candidate,
                result.output_files or [],
                self.csv_path,
                save_to_database=self.save_downloads_to_database,
            )
            self._mark_candidate_download_status(CANDIDATE_DOWNLOADED, filename=names)
            self.log_message.emit(
                "SUCCESS",
                f"{self._active_candidate.beat_id}: {result.message} File: {names}",
            )
        else:
            self._handle_current_error(result.message, level="WARN")

    def _mark_candidate_download_status(self, status: str, filename: str = "", error: str = "") -> None:
        """Cập nhật trạng thái download của candidate hiện tại và báo về UI."""
        if not self._active_candidate:
            return
        self._active_candidate.download_status = status
        if filename:
            self._active_candidate.download_filename = filename
        if error:
            self._active_candidate.download_error = error
        elif status != CANDIDATE_DOWNLOAD_ERROR:
            self._active_candidate.download_error = ""
        self.candidate_status_changed.emit(self._active_candidate)

    def _mark_detached_candidate_downloaded(
        self,
        candidate: StockCandidate,
        filename: str,
        path: Path,
        output_dir: Path,
        csv_path: Path | None = None,
    ) -> None:
        if is_supported_archive(path):
            self._process_detached_archive(candidate, path, output_dir, csv_path)
            return
        candidate.download_status = CANDIDATE_DOWNLOADED
        candidate.download_filename = filename
        candidate.download_error = ""
        self._persistence.register_downloaded_asset(candidate, [path], csv_path, save_to_database=self.save_downloads_to_database)
        self._remember_used_asset_path(path)
        self.log_message.emit("SUCCESS", f"{candidate.beat_id}: đã lưu file {filename}")
        self.candidate_status_changed.emit(candidate)

    def _process_detached_archive(
        self,
        candidate: StockCandidate,
        archive_path: Path,
        output_dir: Path,
        csv_path: Path | None = None,
    ) -> None:
        if not archive_path.is_file():
            self._mark_detached_candidate_error(candidate, f"Chưa thấy file nén để giải nén: {archive_path.name}")
            return
        try:
            result = process_downloaded_archive(archive_path, candidate.beat_id, output_dir)
        except Exception as exc:
            self._mark_detached_candidate_error(candidate, f"Lỗi giải nén file {archive_path.name}: {exc}")
            return
        if not result.video_count:
            self._mark_detached_candidate_error(candidate, result.message)
            return
        names = ", ".join(path.name for path in (result.output_files or []))
        candidate.download_status = CANDIDATE_DOWNLOADED
        candidate.download_filename = names
        candidate.download_error = ""
        self._persistence.register_downloaded_asset(candidate, result.output_files or [], csv_path, save_to_database=self.save_downloads_to_database)
        for output_file in result.output_files or []:
            self._remember_used_asset_path(output_file)
        self.log_message.emit("SUCCESS", f"{candidate.beat_id}: {result.message} File: {names}")
        self.candidate_status_changed.emit(candidate)

    def _mark_detached_candidate_error(self, candidate: StockCandidate, message: str) -> None:
        candidate.download_status = CANDIDATE_DOWNLOAD_ERROR
        candidate.download_error = message
        self.log_message.emit("ERROR", f"{candidate.beat_id}: {message}")
        self.candidate_status_changed.emit(candidate)






