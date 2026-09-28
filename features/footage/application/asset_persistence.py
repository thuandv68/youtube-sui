"""Ghi asset đã tải vào SQLite + CSV và tải thumbnail ở nền.

Tách khỏi `download_runner.py` để runner chỉ lo điều phối tải file, không cần biết
chi tiết schema DB/CSV. Thumbnail chạy trên thread riêng vì tải ảnh không được chặn
bước ghi DB/CSV chính.
"""

from __future__ import annotations

from pathlib import Path
from typing import Callable

from PySide6.QtCore import QObject, QThread, Signal

from features.footage.project.beat_csv_writer import update_beat_asset_usage
from features.footage.project.csv_progress import CsvProgress, candidate_progress_key
from features.footage.domain.models import StockCandidate
from features.footage.domain.source_provider import normalize_source_url, resolve_source_provider
from features.footage.storage.asset_library import AssetLibrary
from features.footage.storage.thumbnail_saver import save_asset_thumbnail


LogCallback = Callable[[str, str], None]


class _ThumbnailFetchWorker(QThread):
    """Tải + lưu thumbnail ở thread riêng để không chặn luồng download/ghi DB chính."""

    fetched = Signal(object, object, object, object, bool)  # candidate, asset_path, csv_path, thumbnail_path, update_database

    def __init__(
        self,
        candidate: StockCandidate,
        asset_path: Path,
        csv_path: Path,
        update_database: bool = True,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.candidate = candidate
        self.asset_path = asset_path
        self.csv_path = csv_path
        self.update_database = update_database

    def run(self) -> None:
        thumbnail_path = save_asset_thumbnail(self.candidate.thumbnail_url, self.asset_path)
        self.fetched.emit(self.candidate, self.asset_path, self.csv_path, thumbnail_path, self.update_database)


class AssetPersistence(QObject):
    """Lưu asset đã tải vào DB/CSV và cập nhật thumbnail sau khi tải xong."""

    def __init__(self, log_message: LogCallback, write_download_log: LogCallback, parent=None) -> None:
        super().__init__(parent)
        self._log_message = log_message
        self._write_download_log = write_download_log
        self._thumbnail_workers: list[_ThumbnailFetchWorker] = []

    def register_downloaded_asset(
        self,
        candidate: StockCandidate,
        asset_paths: list[Path],
        csv_path: Path | None,
        save_to_database: bool = True,
    ) -> None:
        """Ghi asset vào CSV/progress; nếu bật thì upsert thêm vào SQLite và lưu thumbnail."""
        if not csv_path:
            return
        asset_path = next((path for path in asset_paths if path and path.is_file()), None)
        if asset_path is None:
            self._log_message("WARN", f"{candidate.beat_id}: không thấy file để ghi asset DB.")
            return

        source_url = normalize_source_url(candidate.item_url)
        candidate.provider = resolve_source_provider(candidate, source_url)
        if not save_to_database:
            candidate.path = str(asset_path.resolve())
            self.write_candidate_usage_to_csv(candidate, csv_path)
            self._write_download_log(
                "INFO",
                f"{candidate.beat_id}: asset_csv_updated_without_db | provider={candidate.provider} | "
                f"path={candidate.path} | file={asset_path.name}",
            )
            self._start_thumbnail_fetch(candidate, asset_path, csv_path, update_database=False)
            return

        try:
            library = AssetLibrary()
            try:
                record = library.upsert_downloaded_asset(
                    candidate=candidate,
                    csv_path=csv_path,
                    asset_path=asset_path,
                )
            finally:
                library.close()
        except Exception as exc:
            self._log_message("WARN", f"{candidate.beat_id}: không cập nhật được asset DB: {exc}")
            self._write_download_log("WARN", f"{candidate.beat_id}: asset_db_update_failed | {exc}")
            return

        candidate.provider = record.source_provider
        # CSV nhận đường dẫn TUYỆT ĐỐI; DB vẫn giữ relative_path như cũ.
        candidate.path = str(record.absolute_path)
        self.write_candidate_usage_to_csv(candidate, csv_path)
        self._write_download_log(
            "INFO",
            f"{candidate.beat_id}: asset_db_updated | provider={record.source_provider} | "
            f"path={record.relative_path} | file={asset_path.name}",
        )
        self._start_thumbnail_fetch(candidate, asset_path, csv_path)

    def write_candidate_usage_to_csv(self, candidate: StockCandidate, csv_path: Path | None) -> None:
        """Ghi 2 cột provider/path vào đúng row của CSV nguồn."""
        if not csv_path or not candidate.provider or not candidate.path:
            return
        try:
            update_beat_asset_usage(
                csv_path,
                row_number=candidate.source_row_number,
                beat_id=candidate.beat_id,
                asset_id=candidate.asset_id,
                provider=candidate.provider,
                path=candidate.path,
            )
        except Exception as exc:
            self._log_message("WARN", f"{candidate.beat_id}: không cập nhật được provider/path vào CSV: {exc}")
            return
        # Nhớ lại row này do tool điền, để lần mở CSV sau phân biệt được với row có sẵn.
        CsvProgress.load(csv_path).mark_filled(
            candidate_progress_key(candidate),
            candidate.provider,
            candidate.path,
            candidate.download_status,
        )

    def wait_for_thumbnail_workers(self, timeout_ms: int = 1500) -> None:
        """Chờ các worker thumbnail còn chạy khi user bấm Stop."""
        for worker in list(self._thumbnail_workers):
            worker.wait(timeout_ms)

    def _start_thumbnail_fetch(
        self,
        candidate: StockCandidate,
        asset_path: Path,
        csv_path: Path,
        update_database: bool = True,
    ) -> None:
        """Tải thumbnail ở nền; không được chặn bước ghi DB/CSV chính vừa xong ở trên."""
        if not str(candidate.thumbnail_url or "").strip():
            return
        worker = _ThumbnailFetchWorker(candidate, asset_path, csv_path, update_database=update_database, parent=self)
        worker.fetched.connect(self._handle_thumbnail_fetched)
        worker.finished.connect(lambda w=worker: self._cleanup_thumbnail_worker(w))
        self._thumbnail_workers.append(worker)
        worker.start()

    def _cleanup_thumbnail_worker(self, worker: _ThumbnailFetchWorker) -> None:
        if worker in self._thumbnail_workers:
            self._thumbnail_workers.remove(worker)
        worker.deleteLater()

    def _handle_thumbnail_fetched(
        self,
        candidate: StockCandidate,
        asset_path: Path,
        csv_path: Path,
        thumbnail_path: Path | None,
        update_database: bool = True,
    ) -> None:
        if thumbnail_path is None:
            return
        if not update_database:
            self._write_download_log("INFO", f"{candidate.beat_id}: thumbnail_saved_without_db | file={thumbnail_path.name}")
            return
        try:
            library = AssetLibrary()
            try:
                library.upsert_downloaded_asset(
                    candidate=candidate,
                    csv_path=csv_path,
                    asset_path=asset_path,
                    thumbnail_path=thumbnail_path,
                )
            finally:
                library.close()
        except Exception as exc:
            self._write_download_log("WARN", f"{candidate.beat_id}: cap_nhat_thumbnail_path_that_bai | {exc}")
            return
        self._write_download_log("INFO", f"{candidate.beat_id}: thumbnail_saved | file={thumbnail_path.name}")
