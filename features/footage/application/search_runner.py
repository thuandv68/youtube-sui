"""Workflow runner chạy tuần tự từng row CSV."""

from __future__ import annotations

import json
import os
from pathlib import Path

from PySide6.QtCore import QObject, QThread, QTimer, Signal

from features.footage.ai.scorer import AISelectionWorker
from features.footage.ai.usage_tracker import AIUsageTracker
from app.constants import DEFAULT_SEARCH_DELAY_MS
from app.settings_service import AppSettings
from features.footage.domain.models import (
    CANDIDATE_DOWNLOADED,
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
    SearchInputRow,
    SelectionResult,
)
from features.footage.domain.rule_scorer import select_candidate_with_rules
from features.footage.domain.source_provider import DEFAULT_SOURCE_PROVIDER, infer_search_provider, normalize_source_url, resolve_source_provider
from infrastructure.browser.controller import BrowserController
from providers.stock.envato.candidate_mapper import parse_candidates
from providers.stock.envato.constants import (
    DEFAULT_ENVATO_PHOTO_SEARCH_URL_TEMPLATE,
    DEFAULT_ENVATO_SEARCH_URL_TEMPLATE,
)
from providers.stock.envato.page_extractor import EXTRACT_WITH_DEBUG_SCRIPT, SCROLL_RESULTS_SCRIPT
from providers.stock.envato.search_url_builder import build_envato_search_url
from providers.stock.pexels.provider import search_pexels_assets
from providers.stock.pixabay.provider import search_pixabay_assets
from providers.stock.wikimedia.provider import search_wikimedia_assets
from providers.stock.dvids.provider import search_dvids_assets
from features.footage.storage.asset_library import AssetLibrary


PROVIDER_ENVATO = "envato"
PROVIDER_PEXELS = "pexels"
PROVIDER_PIXABAY = "pixabay"
PROVIDER_WIKIMEDIA = "wikimedia"
PROVIDER_DVIDS = "dvids"
API_SEARCH_PROVIDERS = (PROVIDER_PEXELS, PROVIDER_PIXABAY, PROVIDER_WIKIMEDIA, PROVIDER_DVIDS)

# Row mang 1 trong 2 trạng thái này đã có sẵn asset -> bỏ qua khi chạy queue.
ROW_ASSET_READY_STATUSES = (ROW_ASSET_PREFILLED, ROW_ASSET_DOWNLOADED, ROW_ASSET_REUSED)

# Candidate lấy từ recovery đã tải xong rồi -> nhãn row phải phản ánh đúng điều đó,
# không được hạ về ROW_FOUND ("Đã chọn") làm lệch trạng thái trước khi tắt tool.
DOWNLOADED_TO_ROW_STATUS = {
    CANDIDATE_DOWNLOADED: ROW_ASSET_DOWNLOADED,
    CANDIDATE_REUSED: ROW_ASSET_REUSED,
}


class ProviderSearchWorker(QThread):
    """Chạy tìm kiếm qua API của provider mà không chặn thread UI."""

    search_succeeded = Signal(object)
    search_failed = Signal(str)
    log_message = Signal(str, str)

    def __init__(
        self,
        provider: str,
        row: SearchInputRow,
        settings: AppSettings,
        target_count: int,
    ) -> None:
        super().__init__()
        self.provider = provider
        self.row = row
        self.settings = settings
        self.target_count = target_count

    def run(self) -> None:
        try:
            if self.isInterruptionRequested():
                return
            if self.provider == PROVIDER_PEXELS:
                candidates = search_pexels_assets(
                    self.row,
                    self.settings,
                    target_count=self.target_count,
                    log=lambda level, message: self.log_message.emit(level, message),
                )
            elif self.provider == PROVIDER_PIXABAY:
                candidates = search_pixabay_assets(self.row, self.settings, target_count=self.target_count)
            elif self.provider == PROVIDER_WIKIMEDIA:
                candidates = search_wikimedia_assets(self.row, self.settings, target_count=self.target_count)
            elif self.provider == PROVIDER_DVIDS:
                candidates = search_dvids_assets(self.row, self.settings, target_count=self.target_count)
            else:
                raise ValueError(f"Provider chưa hỗ trợ API search: {self.provider}")
        except Exception as exc:
            self.search_failed.emit(str(exc))
            return
        if self.isInterruptionRequested():
            return
        self.search_succeeded.emit(candidates)


class JobRunner(QObject):
    """Điều phối workflow: mỗi row CSV search theo `visual_query` và chọn 1 stock đại diện."""

    row_updated = Signal(object)
    candidate_found = Signal(object)
    candidate_pool_updated = Signal(str, object, object)
    candidate_reselected = Signal(object, object)
    candidate_reselection_failed = Signal(object, str)
    row_selection_ready = Signal(object)
    codex_session_changed = Signal(str)
    log_message = Signal(str, str)
    progress_changed = Signal(int, int, int)
    run_finished = Signal()
    run_started = Signal()

    def __init__(self, browser: BrowserController, search_delay_ms: int = DEFAULT_SEARCH_DELAY_MS) -> None:
        super().__init__()
        self.browser = browser
        self.search_delay_ms = search_delay_ms
        self.settings = AppSettings()
        self.target_candidates_per_query = 10
        self.search_url_template = DEFAULT_ENVATO_SEARCH_URL_TEMPLATE
        self.photo_search_url_template = DEFAULT_ENVATO_PHOTO_SEARCH_URL_TEMPLATE
        self.max_extract_attempts = 8
        self.extract_retry_delay_ms = 1700
        self.ai_scoring_enabled = False
        self.ai_thumbnail_scoring_enabled = False
        self.ai_engine = "api"
        self.openai_api_key = ""
        self.openai_model = ""
        self.codex_model = ""
        self.codex_reasoning_effort = "medium"
        self.codex_session_id = ""
        self.ai_retry_enabled = True
        self.ai_retry_attempts = 2
        self.pause_after_each_selection = False
        self.save_downloads_to_database = True
        self.rows: list[SearchInputRow] = []
        self.csv_path: Path | None = None
        self.selected_candidates: list[StockCandidate] = []
        self.candidate_pools_by_row_id: dict[str, list[StockCandidate]] = {}
        self.rejected_candidate_ids_by_row_id: dict[str, set[str]] = {}
        self._recovered_candidates_by_row_id: dict[str, StockCandidate] = {}
        self._used_item_keys: set[str] = set()
        self._candidate_asset_path_key_cache: dict[str, str] = {}
        self._current_row_candidates: list[StockCandidate] = []
        self._current_row_seen_keys: set[str] = set()
        self._current_selected_candidate: StockCandidate | None = None
        self._current_query_candidates: dict[str, StockCandidate] = {}
        self._current_queries: list[str] = []
        self._current_query_index = -1
        self._current_query = ""
        self._current_target_per_query = self.target_candidates_per_query
        self._row_topup_used = False
        self.current_index = -1
        self.running = False
        self._paused_after_selection = False
        self._waiting_for_page = False
        self._extract_attempt = 0
        self._ai_worker: AISelectionWorker | None = None
        self._ai_worker_mode = ""
        self._provider_search_worker: ProviderSearchWorker | None = None
        # Giữ tham chiếu mọi QThread đến khi `finished`: QThread mất tham chiếu Python khi còn chạy thì
        # Qt gọi qFatal("Destroyed while thread is still running") và app thoát không báo lỗi.
        self._live_workers: set[QThread] = set()
        self._reselect_old_candidate: StockCandidate | None = None
        self._ai_usage = AIUsageTracker()
        self.browser.load_finished.connect(self._on_page_loaded)

    def apply_settings(self, settings: AppSettings) -> None:
        """Áp dụng settings runtime cho workflow."""
        self.settings = settings
        self.target_candidates_per_query = settings.top_results_per_query
        self.search_url_template = settings.search_url_template
        self.photo_search_url_template = settings.photo_search_url_template
        self.max_extract_attempts = settings.max_scroll_attempts_per_query
        self.search_delay_ms = int(settings.page_load_wait_seconds * 1000)
        self.extract_retry_delay_ms = int(settings.scroll_wait_seconds * 1000)
        self.ai_scoring_enabled = settings.ai_scoring_enabled
        self.ai_thumbnail_scoring_enabled = settings.ai_thumbnail_scoring_enabled
        self.ai_engine = settings.ai_engine
        self.openai_api_key = settings.openai_api_key
        self.openai_model = settings.openai_model
        self.codex_model = settings.codex_model
        self.codex_reasoning_effort = settings.codex_reasoning_effort
        self.ai_retry_enabled = settings.ai_retry_enabled
        self.ai_retry_attempts = settings.ai_retry_attempts
        self.save_downloads_to_database = settings.save_downloads_to_database

    def set_codex_session_id(self, session_id: str) -> None:
        """UI gọi khi import/khôi phục CSV để gắn đúng phiên Codex CLI của project đó."""
        self.codex_session_id = session_id or ""

    def start(
        self,
        rows: list[SearchInputRow],
        recovered_candidates: list[StockCandidate] | None = None,
        candidate_pools_by_row_id: dict[str, list[StockCandidate]] | None = None,
        rejected_candidate_ids_by_row_id: dict[str, set[str]] | None = None,
        csv_path: str | Path | None = None,
    ) -> None:
        if self.running:
            return
        self.rows = rows
        self.csv_path = Path(csv_path) if csv_path else None
        self._candidate_asset_path_key_cache = {}
        recovered_candidates = recovered_candidates or []
        self.candidate_pools_by_row_id = {
            row_id: list(pool)
            for row_id, pool in (candidate_pools_by_row_id or {}).items()
        }
        self.rejected_candidate_ids_by_row_id = {
            row_id: set(ids)
            for row_id, ids in (rejected_candidate_ids_by_row_id or {}).items()
        }
        self._recovered_candidates_by_row_id = {candidate.source_row_id: candidate for candidate in recovered_candidates}
        self.selected_candidates = list(self._recovered_candidates_by_row_id.values())
        self._refresh_used_item_keys()
        self.current_index = -1
        self._paused_after_selection = False
        self._current_selected_candidate = None
        self._ai_usage.reset()
        self.running = True
        for row in self.rows:
            row.error = ""
            if row.status not in ROW_ASSET_READY_STATUSES:
                # Row đã có asset sẵn trong CSV thì giữ nguyên trạng thái - reset về
                # ROW_PENDING sẽ làm mất dấu và tool đi tìm footage lại, tốn quota.
                candidate = self._recovered_candidates_by_row_id.get(row.row_id)
                if candidate is not None:
                    row.status = DOWNLOADED_TO_ROW_STATUS.get(candidate.download_status, ROW_FOUND)
                else:
                    row.status = ROW_PENDING
            self.row_updated.emit(row)
        self.run_started.emit()
        self.log_message.emit("INFO", f"Bắt đầu xử lý {len(rows)} footage request.")
        self._process_next_row()

    def stop(self) -> None:
        if not self.running and not self.has_active_workers():
            return
        self.running = False
        self._paused_after_selection = False
        self._waiting_for_page = False
        self._stop_provider_search_worker()
        self._stop_ai_worker()
        self.log_message.emit("WARN", "Đã dừng workflow theo yêu cầu người dùng.")
        self.run_finished.emit()

    def has_active_workers(self) -> bool:
        ai_active = bool(self._ai_worker and self._ai_worker.isRunning())
        provider_active = bool(self._provider_search_worker and self._provider_search_worker.isRunning())
        return ai_active or provider_active

    def resume_next_row(self) -> None:
        """Tiếp tục row kế tiếp sau khi UI xử lý xong candidate đã chọn."""
        if not self.running or not self._paused_after_selection:
            return
        self._paused_after_selection = False
        self._current_selected_candidate = None
        QTimer.singleShot(500, self._process_next_row)

    def is_paused_after_selection(self) -> bool:
        """Cho UI biết runner đang chờ download candidate hiện tại hay không."""
        return self.running and self._paused_after_selection

    def set_reselection_context(
        self,
        rows: list[SearchInputRow],
        selected_candidates: list[StockCandidate],
        candidate_pools_by_row_id: dict[str, list[StockCandidate]],
        rejected_candidate_ids_by_row_id: dict[str, set[str]],
        csv_path: str | Path | None = None,
    ) -> None:
        """Nạp context đủ để chọn lại candidate khi download thủ công từ recovery."""
        self.rows = rows
        if csv_path is not None:
            self.csv_path = Path(csv_path)
        self._candidate_asset_path_key_cache = {}
        self.selected_candidates = list(selected_candidates)
        self.candidate_pools_by_row_id = {
            row_id: list(pool)
            for row_id, pool in candidate_pools_by_row_id.items()
        }
        self.rejected_candidate_ids_by_row_id = {
            row_id: set(ids)
            for row_id, ids in rejected_candidate_ids_by_row_id.items()
        }
        self._refresh_used_item_keys()

    def _process_next_row(self) -> None:
        if not self.running:
            return

        self.current_index += 1
        if self.current_index >= len(self.rows):
            self.running = False
            self.log_message.emit("SUCCESS", "Hoàn tất request queue.")
            self._log_ai_cost_total()
            self.progress_changed.emit(len(self.rows), len(self.rows), len(self.selected_candidates))
            self.run_finished.emit()
            return

        row = self.rows[self.current_index]
        if row.status in ROW_ASSET_READY_STATUSES:
            # Row đã có asset trong CSV -> không search, không tốn quota provider.
            self.progress_changed.emit(self.current_index + 1, len(self.rows), len(self.selected_candidates))
            QTimer.singleShot(10, self._process_next_row)
            return

        if row.row_id in self._recovered_candidates_by_row_id:
            candidate = self._recovered_candidates_by_row_id[row.row_id]
            row.status = DOWNLOADED_TO_ROW_STATUS.get(candidate.download_status, ROW_FOUND)
            row.error = ""
            self.row_updated.emit(row)
            self.log_message.emit("INFO", f"{row.beat_id}: dùng card đã lưu trong recovery, bỏ qua search/AI.")
            self.progress_changed.emit(self.current_index + 1, len(self.rows), len(self.selected_candidates))
            if self.pause_after_each_selection and candidate.download_status not in {CANDIDATE_DOWNLOADED, CANDIDATE_REUSED}:
                self._pause_for_selected_candidate(candidate)
                return
            QTimer.singleShot(100, self._process_next_row)
            return

        row.status = ROW_SEARCHING
        row.error = ""
        self.row_updated.emit(row)
        self.progress_changed.emit(self.current_index, len(self.rows), len(self.selected_candidates))

        self._current_row_candidates = []
        self._current_row_seen_keys = set()
        self._current_selected_candidate = None
        self._current_query_candidates = {}
        self._current_queries = self._build_search_queries(row)
        self._current_query_index = -1
        self._current_query = ""
        self._current_target_per_query = self.target_candidates_per_query
        self._row_topup_used = False
        self.log_message.emit(
            "INFO",
            f"{row.beat_id}: bắt đầu request với {len(self._current_queries)} lượt search.",
        )
        self._process_next_query()

    def _build_search_queries(self, row: SearchInputRow) -> list[str]:
        """Mỗi row CSV mới dùng đúng một `visual_query` hoàn chỉnh để search Envato."""
        query = row.visual_query.strip()
        return [query] if query else []

    def _build_search_url_for_row(self, row: SearchInputRow, query: str) -> str:
        """Build search URL theo loại asset của row."""
        if row.item_type == "photos":
            return build_envato_search_url(query, self.photo_search_url_template)

        overrides: dict[str, str] = {}
        if row.min_media_length:
            overrides["filter.min_media_length"] = row.min_media_length
        if row.max_media_length:
            overrides["filter.max_media_length"] = row.max_media_length
        return build_envato_search_url(query, self.search_url_template, overrides=overrides)

    def _process_next_query(self) -> None:
        if not self.running:
            return

        row = self.rows[self.current_index]
        self._current_query_index += 1
        if self._current_query_index >= len(self._current_queries):
            self._finish_current_row(row)
            return

        self._current_query = self._current_queries[self._current_query_index]
        self._extract_attempt = 0
        self._current_query_candidates = {}
        provider = self._row_provider(row)
        url = self._build_search_url_for_row(row, self._current_query)
        self.log_message.emit(
            "INFO",
            f"{row.beat_id}: tìm trên {provider}, query "
            f"{self._current_query_index + 1}/{len(self._current_queries)} - {self._current_query}",
        )
        if provider in API_SEARCH_PROVIDERS:
            self._start_provider_search(row, provider)
            return
        if provider != PROVIDER_ENVATO:
            row.status = ROW_ERROR
            row.error = f"Provider chưa hỗ trợ search: {provider}"
            self.log_message.emit("ERROR", f"{row.beat_id}: {row.error}")
            self._finalize_current_row(row)
            return

        self._waiting_for_page = True
        self.browser.load_url(url)

    def _start_provider_search(self, row: SearchInputRow, provider: str) -> None:
        worker = ProviderSearchWorker(provider, row, self.settings, self._current_target_per_query)
        worker.log_message.connect(self.log_message)
        worker.search_succeeded.connect(self._handle_provider_search_success)
        worker.search_failed.connect(self._handle_provider_search_failed)
        worker.finished.connect(self._cleanup_provider_search_worker)
        self._live_workers.add(worker)
        self._provider_search_worker = worker
        worker.start()

    def _from_stale_worker(self, current: QThread | None, sender: QObject | None = None) -> bool:
        """Tín hiệu đến từ worker đã bị thay bằng worker mới (vd. chọn lại candidate ngay sau khi AI chọn)."""
        sender = sender if sender is not None else self.sender()
        return isinstance(sender, QThread) and sender is not current

    def _retire_finished_worker(self, current: QThread | None) -> bool:
        """Slot `finished`: thả tham chiếu giữ worker; True nếu đó là worker hiện tại (được phép dọn state)."""
        # Giữ biến cục bộ: discard có thể bỏ tham chiếu cuối, sau đó self.sender() trả None.
        worker = self.sender()
        self._live_workers.discard(worker)
        return not self._from_stale_worker(current, worker)

    def _handle_provider_search_success(self, candidates: object) -> None:
        if self._from_stale_worker(self._provider_search_worker):
            return
        if not self.running or self.current_index < 0 or self.current_index >= len(self.rows):
            return

        row = self.rows[self.current_index]
        provider_label = self._row_provider(row)
        new_count = 0
        for candidate in candidates if isinstance(candidates, list) else []:
            if not isinstance(candidate, StockCandidate):
                continue
            key = self._candidate_key(candidate)
            if key in self._current_row_seen_keys:
                continue
            self._current_row_seen_keys.add(key)
            self._current_query_candidates[key] = candidate
            self._current_row_candidates.append(candidate)
            new_count += 1

        if new_count:
            self.log_message.emit(
                "SUCCESS",
                f"{row.beat_id}: thêm {new_count} candidate {provider_label}, "
                f"row_total={len(self._current_row_candidates)}.",
            )
        else:
            self.log_message.emit("WARN", f"{row.beat_id}: {provider_label} không trả candidate phù hợp.")
        self._process_next_query()

    def _handle_provider_search_failed(self, error: str) -> None:
        if self._from_stale_worker(self._provider_search_worker):
            return
        if not self.running or self.current_index < 0 or self.current_index >= len(self.rows):
            return
        row = self.rows[self.current_index]
        provider_label = self._row_provider(row)
        row.status = ROW_ERROR
        row.error = error
        self.log_message.emit("ERROR", f"{row.beat_id}: {provider_label} search lỗi - {error}")
        self._finalize_current_row(row)

    def _cleanup_provider_search_worker(self) -> None:
        if not self._retire_finished_worker(self._provider_search_worker):
            return
        self._provider_search_worker = None

    def _stop_provider_search_worker(self) -> None:
        worker = self._provider_search_worker
        if worker and worker.isRunning():
            worker.requestInterruption()
            worker.quit()

    def _stop_ai_worker(self) -> None:
        worker = self._ai_worker
        if worker and worker.isRunning():
            worker.requestInterruption()

    @staticmethod
    def _row_provider(row: SearchInputRow) -> str:
        return infer_search_provider(row.provider, row.visual_query) or DEFAULT_SOURCE_PROVIDER

    def _on_page_loaded(self, ok: bool) -> None:
        if not self.running or not self._waiting_for_page:
            return
        self._waiting_for_page = False

        row = self.rows[self.current_index]
        if not ok:
            self.log_message.emit(
                "ERROR",
                f"{row.beat_id}: trang Envato load thất bại với query `{self._current_query}`.",
            )
            self._process_next_query()
            return

        QTimer.singleShot(self.search_delay_ms, self._extract_current_page)

    def _extract_current_page(self) -> None:
        if not self.running:
            return
        self._extract_attempt += 1
        self.browser.run_javascript(EXTRACT_WITH_DEBUG_SCRIPT, self._handle_extract_result)

    def _handle_extract_result(self, raw_results: object) -> None:
        if not self.running:
            return

        row = self.rows[self.current_index]
        debug = {}
        error = ""
        if isinstance(raw_results, str):
            try:
                raw_results = json.loads(raw_results)
            except json.JSONDecodeError:
                self.log_message.emit(
                    "WARN",
                    f"{row.beat_id}: extractor trả về string không phải JSON: {raw_results[:180]}",
                )

        if isinstance(raw_results, dict):
            debug = raw_results.get("debug") if isinstance(raw_results.get("debug"), dict) else {}
            error = str(raw_results.get("error") or "")
            raw_results = raw_results.get("results")
        elif raw_results is None:
            self.log_message.emit("WARN", f"{row.beat_id}: extractor trả về None.")
        elif raw_results == "":
            self.log_message.emit("WARN", f"{row.beat_id}: extractor trả về string rỗng.")
        else:
            self.log_message.emit("WARN", f"{row.beat_id}: extractor trả về kiểu lạ: {type(raw_results).__name__}.")

        raw_count = len(raw_results) if isinstance(raw_results, list) else 0
        debug_text = ""
        if debug:
            debug_text = (
                f" | card={debug.get('item_card', 0)}, "
                f"select={debug.get('select_item', 0)}, "
                f"stock={debug.get('stock_video_select_item', 0)}, "
                f"img={debug.get('img', 0)}, video={debug.get('video', 0)}, "
                f"ready={debug.get('ready_state', '-')}"
            )
        self.log_message.emit(
            "INFO",
            f"{row.beat_id}: query `{self._current_query}` extractor lần "
            f"{self._extract_attempt}/{self.max_extract_attempts} thấy {raw_count} raw result{debug_text}.",
        )
        if error:
            self.log_message.emit("WARN", f"{row.beat_id}: lỗi extractor: {error[:220]}")

        remaining = max(0, self._current_target_per_query - len(self._current_query_candidates))
        candidates = parse_candidates(raw_results, row, limit=remaining, searched_query=self._current_query)
        new_count = 0
        for candidate in candidates:
            key = self._candidate_key(candidate)
            if key in self._current_row_seen_keys:
                continue
            self._current_row_seen_keys.add(key)
            self._current_query_candidates[key] = candidate
            self._current_row_candidates.append(candidate)
            new_count += 1

        if new_count:
            self.log_message.emit(
                "SUCCESS",
                f"{row.beat_id}: thêm {new_count} candidate tạm cho query `{self._current_query}`, "
                f"query={len(self._current_query_candidates)}/{self._current_target_per_query}, "
                f"row_total={len(self._current_row_candidates)}.",
            )

        if len(self._current_query_candidates) >= self._current_target_per_query:
            self.log_message.emit(
                "SUCCESS",
                f"{row.beat_id}: đã gom đủ {self._current_target_per_query} candidate tạm cho query `{self._current_query}`.",
            )
            self._process_next_query()
            return

        if self._extract_attempt < self.max_extract_attempts:
            if new_count:
                self.log_message.emit("INFO", f"{row.beat_id}: scroll để load thêm candidate.")
            else:
                self.log_message.emit(
                    "WARN",
                    f"{row.beat_id}: chưa thấy candidate mới, scroll/đợi render thêm rồi thử lại.",
                )
            self.browser.run_javascript(SCROLL_RESULTS_SCRIPT, self._handle_scroll_result)
            return

        self.log_message.emit(
            "INFO",
            f"{row.beat_id}: kết thúc query `{self._current_query}` với "
            f"{len(self._current_query_candidates)}/{self._current_target_per_query} candidate tạm; "
            f"row_total={len(self._current_row_candidates)}.",
        )
        self._process_next_query()

    def _handle_scroll_result(self, raw_result: object) -> None:
        if not self.running:
            return
        if isinstance(raw_result, str):
            try:
                result = json.loads(raw_result)
                self.log_message.emit(
                    "INFO",
                    f"Cuộn trang: moved={result.get('moved', 0)}, target={result.get('target_tag', '-')}, "
                    f"scrollables={result.get('scrollable_count', 0)}.",
                )
            except json.JSONDecodeError:
                self.log_message.emit("WARN", f"Scroll trả về dữ liệu không phải JSON: {raw_result[:160]}")
        QTimer.singleShot(self.extract_retry_delay_ms, self._extract_current_page)

    def _finish_current_row(self, row: SearchInputRow) -> None:
        self._store_candidate_pool(row, self._current_row_candidates)
        available = self._available_candidates_for_row(row, self._current_row_candidates)

        if available:
            if self.ai_scoring_enabled:
                self._start_ai_scoring(row, available)
                return
            selection = select_candidate_with_rules(row, available)
            self._complete_current_row_with_selection(row, selection)
        elif self._current_row_candidates and not self._row_topup_used:
            self._row_topup_used = True
            self._current_target_per_query += self.target_candidates_per_query
            self.log_message.emit(
                "WARN",
                f"{row.beat_id}: toàn bộ {len(self._current_row_candidates)} candidate tạm đã được chọn cho "
                f"request khác trước đó, tìm thêm tới top {self._current_target_per_query} cho query hiện tại.",
            )
            self._current_query_index = -1
            self._process_next_query()
            return
        else:
            row.status = ROW_NO_RESULT
            if self._current_row_candidates:
                row.error = "Toàn bộ candidate tìm được đã được chọn cho request khác trước đó."
                self.log_message.emit(
                    "WARN",
                    f"{row.beat_id}: vẫn không có candidate mới sau khi tìm thêm, bỏ qua request này.",
                )
            else:
                row.error = "Không tìm thấy candidate phù hợp để chọn."
                self.log_message.emit("WARN", f"{row.beat_id}: không tìm được candidate nào cho request này.")

        self._finalize_current_row(row)

    def _candidate_key(self, candidate: StockCandidate) -> str:
        """Định danh ổn định của candidate, dùng để loại trùng giữa các row."""
        debug = candidate.raw_metadata.get("debug", {}) if isinstance(candidate.raw_metadata, dict) else {}
        return str(debug.get("item_id") or candidate.item_url).strip()

    def _refresh_used_item_keys(self) -> None:
        self._used_item_keys = {
            key
            for key in (self._candidate_key(candidate) for candidate in self.selected_candidates)
            if key
        }

    def _candidate_is_used_for_row(self, row: SearchInputRow, candidate: StockCandidate) -> bool:
        item_key = self._candidate_key(candidate)
        if item_key and item_key in self._used_item_keys:
            return True
        path_key = self._candidate_asset_path_key(candidate)
        return bool(path_key and path_key in self._used_asset_path_keys_for_row(row))

    def _used_asset_path_keys_for_row(self, row: SearchInputRow) -> set[str]:
        keys: set[str] = set()
        for existing_row in self.rows:
            if existing_row.row_id == row.row_id:
                continue
            key = self._asset_path_key(existing_row.path)
            if key:
                keys.add(key)
        for selected in self.selected_candidates:
            if selected.source_row_id == row.row_id:
                continue
            key = self._candidate_asset_path_key(selected)
            if key:
                keys.add(key)
        return keys

    def _candidate_asset_path_key(self, candidate: StockCandidate) -> str:
        candidate_path_key = self._asset_path_key(candidate.path)
        if candidate_path_key:
            return candidate_path_key
        return self._candidate_existing_asset_path_key(candidate)

    def _candidate_existing_asset_path_key(self, candidate: StockCandidate) -> str:
        if not self.save_downloads_to_database:
            return str()
        source_url = normalize_source_url(candidate.item_url)
        source_provider = resolve_source_provider(candidate, source_url)
        cache_key = source_provider + chr(0) + source_url
        if cache_key in self._candidate_asset_path_key_cache:
            return self._candidate_asset_path_key_cache[cache_key]
        path_key = str()
        if source_provider and source_url:
            try:
                library = AssetLibrary()
                try:
                    record = library.find_by_source(source_provider, source_url)
                finally:
                    library.close()
                if record is not None and record.absolute_path.is_file():
                    path_key = self._asset_path_key(record.absolute_path)
            except Exception:
                path_key = str()
        self._candidate_asset_path_key_cache[cache_key] = path_key
        return path_key

    def _asset_path_key(self, path: object) -> str:
        text = str(path or str()).strip().strip(chr(34))
        if not text:
            return str()
        raw_path = Path(text)
        if not raw_path.is_absolute() and self.csv_path:
            raw_path = self.csv_path.resolve().parent.parent / raw_path
        normalized = os.path.normpath(os.path.abspath(os.fspath(raw_path)))
        return os.path.normcase(normalized).casefold()

    def _store_candidate_pool(self, row: SearchInputRow, candidates: list[StockCandidate]) -> None:
        """Lưu candidate pool của row để có thể chọn lại khi download."""
        self.candidate_pools_by_row_id[row.row_id] = list(candidates)
        rejected = self.rejected_candidate_ids_by_row_id.setdefault(row.row_id, set())
        self.candidate_pool_updated.emit(row.row_id, list(candidates), set(rejected))

    def _available_candidates_for_row(
        self,
        row: SearchInputRow,
        candidates: list[StockCandidate],
        ignored_candidate_id: str = "",
    ) -> list[StockCandidate]:
        rejected_ids = self.rejected_candidate_ids_by_row_id.get(row.row_id, set())
        return [
            candidate
            for candidate in candidates
            if candidate.candidate_id not in rejected_ids
            and candidate.candidate_id != ignored_candidate_id
            and not self._candidate_is_used_for_row(row, candidate)
        ]

    def _start_ai_scoring(self, row: SearchInputRow, candidates: list[StockCandidate]) -> None:
        """Gọi AI chọn candidate cho row hiện tại."""
        row.status = ROW_SCORING
        row.error = ""
        self.row_updated.emit(row)
        self.log_message.emit(
            "INFO",
            f"{row.beat_id}: bắt đầu AI scoring {len(candidates)} candidate {self._ai_engine_log_desc()}, "
            f"retry={self._active_ai_retry_attempts()} lần.",
        )
        self._ai_worker_mode = "row"
        self._reselect_old_candidate = None
        self._ai_worker = AISelectionWorker(
            row=row,
            candidates=list(candidates),
            engine=self.ai_engine,
            model=self._active_ai_model(),
            api_key=self.openai_api_key,
            reasoning_effort=self.codex_reasoning_effort,
            codex_session_id=self.codex_session_id,
            retry_attempts=self._active_ai_retry_attempts(),
            thumbnail_scoring_enabled=self.ai_thumbnail_scoring_enabled,
        )
        self._ai_worker.selection_succeeded.connect(self._handle_ai_selection_success)
        self._ai_worker.selection_failed.connect(self._handle_ai_selection_failed)
        self._ai_worker.finished.connect(self._cleanup_ai_worker)
        self._live_workers.add(self._ai_worker)
        self._ai_worker.start()

    def _handle_ai_selection_success(self, selection: SelectionResult) -> None:
        if self._from_stale_worker(self._ai_worker):
            return
        self._update_codex_session_id(selection)
        if self._ai_worker_mode == "reselect":
            self._handle_reselection_success(selection)
            return
        if not self.running or self.current_index < 0 or self.current_index >= len(self.rows):
            return
        row = self.rows[self.current_index]
        self._complete_current_row_with_selection(row, selection)
        usage_text = self._ai_usage.track(selection.usage, self.ai_engine, self.openai_model)
        self._log_ai_mapping_debug(row, selection)
        self.log_message.emit(
            "SUCCESS",
            f"{row.beat_id}: AI đã chọn - {selection.candidate.title}{usage_text}",
        )
        self._finalize_current_row(row)

    def _handle_ai_selection_failed(self, error: str) -> None:
        if self._from_stale_worker(self._ai_worker):
            return
        if self._ai_worker_mode == "reselect":
            old_candidate = self._reselect_old_candidate
            if old_candidate:
                self.candidate_reselection_failed.emit(old_candidate, error)
            self.log_message.emit("ERROR", f"Chọn lại candidate bằng AI lỗi: {error}")
            return
        if not self.running or self.current_index < 0 or self.current_index >= len(self.rows):
            return
        row = self.rows[self.current_index]
        row.status = ROW_AI_ERROR
        row.error = error
        self.log_message.emit("ERROR", f"{row.beat_id}: Lỗi AI - {error}")
        self.row_updated.emit(row)
        self.progress_changed.emit(self.current_index + 1, len(self.rows), len(self.selected_candidates))
        self.running = False
        self._log_ai_cost_total()
        self.run_finished.emit()

    def _cleanup_ai_worker(self) -> None:
        # Worker cũ kết thúc sau khi đã có worker chọn lại: không được bỏ tham chiếu worker mới đang chạy.
        if not self._retire_finished_worker(self._ai_worker):
            return
        self._ai_worker = None
        self._ai_worker_mode = ""
        self._reselect_old_candidate = None

    def _complete_current_row_with_selection(self, row: SearchInputRow, selection: SelectionResult) -> None:
        selected = selection.candidate
        self._current_selected_candidate = selected
        self.selected_candidates.append(selected)
        self._refresh_used_item_keys()
        self.candidate_found.emit(selected)
        row.status = ROW_FOUND
        row.error = ""
        if selection.method == "AI":
            return
        else:
            self.log_message.emit(
                "SUCCESS",
                f"{row.beat_id}: {selection.message} Stock đại diện - {selected.title}",
            )

    def reject_candidate_and_reselect(self, rejected_candidate: StockCandidate, reason: str = "") -> bool:
        """Loại candidate không đạt điều kiện kỹ thuật và chọn lại từ pool của row."""
        row = self._row_by_id(rejected_candidate.source_row_id)
        if not row:
            self.candidate_reselection_failed.emit(rejected_candidate, "Không tìm thấy row để chọn lại candidate.")
            return False

        rejected_ids = self.rejected_candidate_ids_by_row_id.setdefault(row.row_id, set())
        rejected_ids.add(rejected_candidate.candidate_id)
        self._used_item_keys.discard(self._candidate_key(rejected_candidate))

        pool = self.candidate_pools_by_row_id.get(row.row_id, [])
        available = self._available_candidates_for_row(row, pool, ignored_candidate_id=rejected_candidate.candidate_id)
        self.candidate_pool_updated.emit(row.row_id, list(pool), set(rejected_ids))
        if not available:
            message = "Không còn candidate hợp lệ trong pool để chọn lại."
            if reason:
                message = f"{message} Lý do loại gần nhất: {reason}"
            self.candidate_reselection_failed.emit(rejected_candidate, message)
            return False

        self.log_message.emit(
            "INFO",
            f"{row.beat_id}: chọn lại từ {len(available)} candidate còn lại sau khi loại candidate vượt dung lượng.",
        )
        if self.ai_scoring_enabled:
            self._start_reselection_ai_scoring(row, rejected_candidate, available)
            return True

        selection = select_candidate_with_rules(row, available)
        self._complete_reselection(rejected_candidate, selection)
        return True

    def _start_reselection_ai_scoring(
        self,
        row: SearchInputRow,
        old_candidate: StockCandidate,
        candidates: list[StockCandidate],
    ) -> None:
        row.status = ROW_SCORING
        row.error = ""
        self.row_updated.emit(row)
        self._ai_worker_mode = "reselect"
        self._reselect_old_candidate = old_candidate
        self._ai_worker = AISelectionWorker(
            row=row,
            candidates=list(candidates),
            engine=self.ai_engine,
            model=self._active_ai_model(),
            api_key=self.openai_api_key,
            reasoning_effort=self.codex_reasoning_effort,
            codex_session_id=self.codex_session_id,
            retry_attempts=self._active_ai_retry_attempts(),
            thumbnail_scoring_enabled=self.ai_thumbnail_scoring_enabled,
        )
        self._ai_worker.selection_succeeded.connect(self._handle_ai_selection_success)
        self._ai_worker.selection_failed.connect(self._handle_ai_selection_failed)
        self._ai_worker.finished.connect(self._cleanup_ai_worker)
        self._live_workers.add(self._ai_worker)
        self._ai_worker.start()

    def _handle_reselection_success(self, selection: SelectionResult) -> None:
        old_candidate = self._reselect_old_candidate
        if not old_candidate:
            return
        self._complete_reselection(old_candidate, selection)
        usage_text = self._ai_usage.track(selection.usage, self.ai_engine, self.openai_model)
        row = self._row_by_id(selection.candidate.source_row_id)
        if row:
            self._log_ai_mapping_debug(row, selection, prefix="AI chọn lại")
        self.log_message.emit(
            "SUCCESS",
            f"{selection.candidate.beat_id}: AI đã chọn lại - {selection.candidate.title}{usage_text}",
        )

    def _complete_reselection(self, old_candidate: StockCandidate, selection: SelectionResult) -> None:
        new_candidate = selection.candidate
        selected_index = next(
            (
                index
                for index, candidate in enumerate(self.selected_candidates)
                if candidate.candidate_id == old_candidate.candidate_id
            ),
            len(self.selected_candidates),
        )
        self.selected_candidates = [
            candidate
            for candidate in self.selected_candidates
            if candidate.candidate_id != old_candidate.candidate_id
        ]
        self.selected_candidates.insert(min(selected_index, len(self.selected_candidates)), new_candidate)
        self._refresh_used_item_keys()
        row = self._row_by_id(new_candidate.source_row_id)
        if row:
            row.status = ROW_FOUND
            row.error = ""
            self.row_updated.emit(row)
        if selection.method != "AI":
            self.log_message.emit(
                "SUCCESS",
                f"{new_candidate.beat_id}: {selection.message} Stock thay thế - {new_candidate.title}",
            )
        self.candidate_reselected.emit(old_candidate, new_candidate)

    def _row_by_id(self, row_id: str) -> SearchInputRow | None:
        for row in self.rows:
            if row.row_id == row_id:
                return row
        return None

    def _finalize_current_row(self, row: SearchInputRow) -> None:
        self.row_updated.emit(row)
        self.progress_changed.emit(self.current_index + 1, len(self.rows), len(self.selected_candidates))
        if self.pause_after_each_selection and row.status == ROW_FOUND and self._current_selected_candidate:
            self._pause_for_selected_candidate(self._current_selected_candidate)
            return
        QTimer.singleShot(500, self._process_next_row)

    def _pause_for_selected_candidate(self, candidate: StockCandidate) -> None:
        """Tạm dừng search để UI download candidate vừa chọn."""
        self._paused_after_selection = True
        self.log_message.emit(
            "INFO",
            f"{candidate.beat_id}: tạm dừng search để download stock đã chọn.",
        )
        self.row_selection_ready.emit(candidate)


    def _log_ai_cost_total(self) -> None:
        if not self.ai_scoring_enabled:
            return
        message = self._ai_usage.total_message(self.ai_engine)
        if message:
            self.log_message.emit("INFO", message)

    def _update_codex_session_id(self, selection: SelectionResult) -> None:
        """Ghi nhận session Codex CLI mới (phiên đầu, hoặc phiên fallback nếu resume thất bại)."""
        if self.ai_engine != "codex_cli" or not selection.session_id:
            return
        if selection.session_id == self.codex_session_id:
            return
        self.codex_session_id = selection.session_id
        self.codex_session_changed.emit(self.codex_session_id)

    def _active_ai_retry_attempts(self) -> int:
        return self.ai_retry_attempts if self.ai_retry_enabled else 0

    def _active_ai_model(self) -> str:
        return self.codex_model if self.ai_engine == "codex_cli" else self.openai_model

    def _ai_engine_log_desc(self) -> str:
        if self.ai_engine == "codex_cli":
            return f"bằng Codex CLI model {self.codex_model} (reasoning={self.codex_reasoning_effort})"
        return f"bằng model {self.openai_model}"

    def _log_ai_mapping_debug(self, row: SearchInputRow, selection: SelectionResult, prefix: str = "Chấm điểm AI") -> None:
        """Ghi log ngắn để debug trường hợp AI trả id lệch hoặc app map sai candidate."""
        if selection.method != "AI":
            return
        debug = selection.debug or {}
        selected_id = str(debug.get("selected_id") or selection.candidate.candidate_id)
        repair_text = "yes" if debug.get("repair_used") else "no"
        raw_output = str(debug.get("raw_output_preview") or "").strip()
        parts = [
            f"{row.beat_id}: {prefix} ánh xạ",
            f"selected_id={selected_id}",
            f"mapped_candidate={selection.candidate.candidate_id}",
            f"candidate_count={debug.get('candidate_count', '-')}",
            f"repair={repair_text}",
        ]
        valid_ids = str(debug.get("valid_ids_preview") or "").strip()
        if valid_ids:
            parts.append(f"valid_ids={valid_ids}")
        if raw_output and raw_output != selected_id:
            parts.append(f"raw={raw_output}")
        self.log_message.emit("INFO", " | ".join(parts))



