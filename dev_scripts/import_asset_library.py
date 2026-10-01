"""Script import tạm thời cho database asset library local.

Script này cố ý tách biệt khỏi workflow của app. Nó quét các thư mục video cũ,
đọc manifest ``*_downloaded.txt``, mở từng URL detail Envato bằng cùng browser
profile mà app dùng, trích metadata trang detail, lưu thumbnail cạnh thư mục
footage và upsert các dòng vào SQLite.

Cách dùng:
    python dev_scripts/import_asset_library.py --channels-root "D:\\YOUTUBE AI\\CHANNEL"
    python dev_scripts/import_asset_library.py --channels-root "D:\\YOUTUBE AI\\CHANNEL" --apply
    python dev_scripts/import_asset_library.py --channels-root "D:\\YOUTUBE AI\\CHANNEL" --apply --limit 20

Mặc định chạy dry-run. Thêm --apply để ghi dòng vào database và lưu thumbnail.
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import shutil
import sqlite3
import sys
import time
import unicodedata
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

APP_ROOT = Path(__file__).resolve().parents[1]
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

from PySide6.QtCore import QObject, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkReply, QNetworkRequest
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import QApplication, QLabel, QProgressBar, QTextEdit, QVBoxLayout, QWidget

from app.paths import app_icon_path, browser_profile_dir, user_data_dir
from app.settings_service import load_settings
from infrastructure.browser.controller import BrowserController
from infrastructure.proxy.proxy_service import apply_app_proxy, proxy_summary


DEFAULT_CHANNELS_ROOT = Path(r"D:\YOUTUBE AI\CHANNEL")
DB_NAME = "asset_library.sqlite3"
REPORT_DIR_NAME = "import_reports"
MEDIA_EXTENSIONS = {
    ".mp4",
    ".mov",
    ".m4v",
    ".avi",
    ".mkv",
    ".webm",
    ".jpg",
    ".jpeg",
    ".png",
    ".webp",
}
IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp"}
BEAT_PREFIX_RE = re.compile(r"^(B\d+)(?:[_\-\s]|$)", re.IGNORECASE)
MANIFEST_PATTERNS = ("*_downloaded.txt", "downloaded.txt", "download.txt")


@dataclass(frozen=True)
class ManifestEntry:
    beat_id: str
    short_title: str
    source_url: str


@dataclass(frozen=True)
class ImportJob:
    channel_code: str
    channel_name: str
    channel_root: Path
    video_code: str
    footage_dir: Path
    asset_file: Path
    manifest_entry: ManifestEntry
    asset_type: str
    source_provider: str

    @property
    def beat_id(self) -> str:
        return self.manifest_entry.beat_id

    @property
    def source_url(self) -> str:
        return self.manifest_entry.source_url


@dataclass(frozen=True)
class DetailMetadata:
    title: str
    description: str
    thumbnail_url: str
    duration_seconds: float | None


@dataclass
class ImportStats:
    footage_dirs: int = 0
    manifest_files: int = 0
    manifest_entries: int = 0
    matched_jobs: int = 0
    skipped_no_url: int = 0
    skipped_no_file: int = 0
    skipped_not_envato: int = 0
    imported: int = 0
    updated: int = 0
    failed: int = 0


DETAIL_METADATA_SCRIPT = r"""
(() => {
  const clean = (value) => String(value || '').replace(/\s+/g, ' ').trim();
  const absoluteUrl = (value) => {
    if (!value) return '';
    try {
      return new URL(value, window.location.href).toString();
    } catch (_) {
      return '';
    }
  };
  const bestFromSrcset = (value) => {
    const srcset = String(value || '').trim();
    if (!srcset) return '';
    const entries = srcset.split(',').map((part) => {
      const bits = part.trim().split(/\s+/);
      const url = bits[0] || '';
      const widthText = bits.find((bit) => /\d+w$/.test(bit)) || '';
      const width = parseInt(widthText.replace('w', ''), 10) || 0;
      return { url, width };
    }).filter((entry) => entry.url);
    entries.sort((a, b) => b.width - a.width);
    return absoluteUrl(entries[0]?.url || '');
  };
  const visibleArea = (element) => {
    const rect = element.getBoundingClientRect();
    if (!rect || rect.width <= 2 || rect.height <= 2) return 0;
    const style = window.getComputedStyle(element);
    if (style.visibility === 'hidden' || style.display === 'none' || Number(style.opacity) === 0) {
      return 0;
    }
    return rect.width * rect.height;
  };
  const firstMatch = (text, patterns) => {
    for (const pattern of patterns) {
      const match = text.match(pattern);
      if (match && match[1]) return clean(match[1]);
    }
    return '';
  };
  const decodeSerialized = (value) => String(value || '')
    .replace(/\\u0026/g, '&')
    .replace(/\\\//g, '/')
    .replace(/\\"/g, '"')
    .replace(/&quot;/g, '"')
    .replace(/&amp;/g, '&');
  const regexEscape = (value) => String(value || '').replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  const previewUrlsFrom = (text) => {
    const decoded = decodeSerialized(text);
    const matches = decoded.match(/https:\/\/elements-resized\.envatousercontent\.com\/[^"'<>\s]+preview_original_resolution[^"'<>\s]+/g) || [];
    return matches.map((url) => absoluteUrl(url));
  };
  const bestPreviewUrl = (urls) => {
    const candidates = urls.filter(Boolean).map((url) => {
      let width = 0;
      try {
        width = Number(new URL(url).searchParams.get('w') || 0);
      } catch (_) {
        width = 0;
      }
      return { url, width };
    });
    candidates.sort((a, b) => b.width - a.width);
    return candidates[0]?.url || '';
  };
  const serializedThumbnailNear = (anchors) => {
    const scriptText = Array.from(document.scripts || []).map((script) => script.textContent || '').join('\n');
    const html = decodeSerialized((document.documentElement?.outerHTML || '') + '\n' + scriptText);
    for (const anchor of anchors.filter(Boolean)) {
      const index = html.indexOf(anchor);
      if (index < 0) continue;
      const segment = html.slice(Math.max(0, index - 5000), index + 24000);
      const previewUrl = bestPreviewUrl(previewUrlsFrom(segment));
      if (previewUrl) return previewUrl;
      const srcsetMatch = segment.match(/"srcSet","([^"]+)"/);
      if (srcsetMatch?.[1]) return bestFromSrcset(decodeSerialized(srcsetMatch[1]));
      const thumbMatch = segment.match(/"thumbnailUrl","([^"]+)"/);
      if (thumbMatch?.[1]) return absoluteUrl(decodeSerialized(thumbMatch[1]));
      const fallbackMatch = segment.match(/"fallbackSrc","([^"]+)"/);
      if (fallbackMatch?.[1]) return absoluteUrl(decodeSerialized(fallbackMatch[1]));
      const blurredMatch = segment.match(/"blurredBackgroundSrc","([^"]+)"/);
      if (blurredMatch?.[1]) return absoluteUrl(decodeSerialized(blurredMatch[1]));
    }

    const titlePattern = title ? new RegExp('"title","' + regexEscape(title) + '"') : null;
    const titleMatch = titlePattern ? html.match(titlePattern) : null;
    if (titleMatch?.index >= 0) {
      const segment = html.slice(Math.max(0, titleMatch.index - 5000), titleMatch.index + 24000);
      const previewUrl = bestPreviewUrl(previewUrlsFrom(segment));
      if (previewUrl) return previewUrl;
      const srcsetMatch = segment.match(/"srcSet","([^"]+)"/);
      if (srcsetMatch?.[1]) return bestFromSrcset(decodeSerialized(srcsetMatch[1]));
    }

    const genericSrcset = html.match(/"srcSet","([^"]*preview_original_resolution[^"]*)"/);
    if (genericSrcset?.[1]) return bestFromSrcset(decodeSerialized(genericSrcset[1]));
    return bestPreviewUrl(previewUrlsFrom(html));
  };
  const parseDurationSeconds = (value) => {
    const text = clean(value).toLowerCase();
    const minuteSecond = text.match(/(\d+)\s*min(?:ute)?s?\s*(\d+)?\s*sec/);
    if (minuteSecond) {
      return Number(minuteSecond[1]) * 60 + Number(minuteSecond[2] || 0);
    }
    const seconds = text.match(/(\d+(?:\.\d+)?)\s*sec/);
    if (seconds) return Number(seconds[1]);
    const clock = text.match(/^(\d+):(\d{2})$/);
    if (clock) return Number(clock[1]) * 60 + Number(clock[2]);
    return null;
  };

  const title = clean(document.querySelector('[data-cy="idp-title"]')?.textContent)
    || clean(document.querySelector('h1')?.textContent);
  const bodyText = clean(document.body?.innerText || '');
  const isPhoto = /\/photos\//.test(window.location.pathname);
  const itemId = window.location.pathname.split('/').filter(Boolean).pop() || '';
  const lengthText = firstMatch(bodyText, [
    /Length\s+([^]+?)\s+Resolution\s+/i,
    /Length\s+(\d+(?:\.\d+)?\s*seconds?)/i,
    /Length\s+(\d+:\d{2})/i
  ]);
  const durationSeconds = isPhoto ? null : parseDurationSeconds(lengthText);
  const description = isPhoto
    ? firstMatch(bodyText, [
        /Commercial License\s+([^]+?)\s+Similar by/i,
        /Commercial License\s+([^]+?)\s+More from/i
      ])
    : firstMatch(bodyText, [
        /Looped\s+(?:Yes|No)\s+([^]+?)\s+Similar by/i,
        /Alpha Channel\s+(?:Yes|No)\s+Looped\s+(?:Yes|No)\s+([^]+?)\s+More from/i
      ]);

  const imageCandidates = Array.from(document.querySelectorAll('img')).map((img) => {
    const srcset = img.getAttribute('srcset') || '';
    const src = img.currentSrc || img.getAttribute('src') || '';
    const url = bestFromSrcset(srcset) || absoluteUrl(src);
    return { url, area: visibleArea(img) };
  }).filter((candidate) => candidate.url && candidate.area > 0);
  imageCandidates.sort((a, b) => b.area - a.area);

  const ogImage = absoluteUrl(document.querySelector('meta[property="og:image"]')?.content || '');
  const posterImage = absoluteUrl(document.querySelector('video[poster]')?.getAttribute('poster') || '');
  const serializedImage = serializedThumbnailNear([
    itemId ? `"itemUuid","${itemId}"` : '',
    itemId,
    title ? `"title","${title}"` : ''
  ]);
  const thumbnailUrl = serializedImage || posterImage || imageCandidates[0]?.url || ogImage;

  return JSON.stringify({
    title,
    description,
    thumbnail_url: thumbnailUrl,
    duration_seconds: durationSeconds
  });
})();
"""


class AssetLibraryDB:
    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.db_path))
        self.conn.row_factory = sqlite3.Row
        self.ensure_schema()

    def close(self) -> None:
        self.conn.close()

    def ensure_schema(self) -> None:
        self.conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS channels (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                channel_code TEXT NOT NULL UNIQUE,
                channel_name TEXT NOT NULL UNIQUE,
                channel_root_path TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS assets (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                channel_id INTEGER NOT NULL,
                video_code TEXT NOT NULL,
                asset_type TEXT NOT NULL CHECK (asset_type IN ('stock-video','photos')),
                file_name TEXT NOT NULL,
                title TEXT NOT NULL DEFAULT '',
                description TEXT NOT NULL DEFAULT '',
                thumbnail_path TEXT NOT NULL DEFAULT '',
                duration_seconds REAL,
                file_size_mb REAL,
                relative_path TEXT NOT NULL,
                source_provider TEXT NOT NULL DEFAULT '',
                source_url TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY(channel_id) REFERENCES channels(id),
                UNIQUE(channel_id, relative_path),
                UNIQUE(source_provider, source_url)
            );
            """
        )
        self.conn.commit()

    def source_url_exists(self, source_provider: str, source_url: str) -> bool:
        row = self.conn.execute(
            "SELECT 1 FROM assets WHERE source_provider = ? AND source_url = ? LIMIT 1",
            (source_provider, source_url),
        ).fetchone()
        return row is not None

    def upsert_job(self, job: ImportJob, metadata: DetailMetadata, thumbnail_path: Path | None) -> str:
        now = datetime.now().isoformat(timespec="seconds")
        channel_id = self._upsert_channel(job, now)
        relative_path = as_posix_relative(job.asset_file, job.channel_root)
        relative_thumb = as_posix_relative(thumbnail_path, job.channel_root) if thumbnail_path else ""
        file_size_mb = round(job.asset_file.stat().st_size / 1024 / 1024, 3)

        existing = self.conn.execute(
            "SELECT id FROM assets WHERE source_provider = ? AND source_url = ? LIMIT 1",
            (job.source_provider, job.source_url),
        ).fetchone()
        if existing is not None:
            self.conn.execute(
                """
                UPDATE assets
                SET title = ?,
                    description = ?,
                    thumbnail_path = CASE WHEN ? != '' THEN ? ELSE thumbnail_path END,
                    duration_seconds = COALESCE(?, duration_seconds),
                    file_size_mb = ?,
                    updated_at = ?
                WHERE id = ?
                """,
                (
                    metadata.title,
                    metadata.description,
                    relative_thumb,
                    relative_thumb,
                    metadata.duration_seconds,
                    file_size_mb,
                    now,
                    int(existing["id"]),
                ),
            )
            self.conn.commit()
            return "updated"

        try:
            self.conn.execute(
                """
                INSERT INTO assets (
                    channel_id, video_code, asset_type, file_name, title, description,
                    thumbnail_path, duration_seconds, file_size_mb, relative_path,
                    source_provider, source_url, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    channel_id,
                    job.video_code,
                    job.asset_type,
                    job.asset_file.name,
                    metadata.title,
                    metadata.description,
                    relative_thumb,
                    metadata.duration_seconds,
                    file_size_mb,
                    relative_path,
                    job.source_provider,
                    job.source_url,
                    now,
                    now,
                ),
            )
            action = "imported"
        except sqlite3.IntegrityError:
            self.conn.execute(
                """
                UPDATE assets
                SET asset_type = ?,
                    file_name = ?,
                    title = ?,
                    description = ?,
                    thumbnail_path = CASE WHEN ? != '' THEN ? ELSE thumbnail_path END,
                    duration_seconds = COALESCE(?, duration_seconds),
                    file_size_mb = ?,
                    source_provider = ?,
                    source_url = ?,
                    updated_at = ?
                WHERE channel_id = ? AND relative_path = ?
                """,
                (
                    job.asset_type,
                    job.asset_file.name,
                    metadata.title,
                    metadata.description,
                    relative_thumb,
                    relative_thumb,
                    metadata.duration_seconds,
                    file_size_mb,
                    job.source_provider,
                    job.source_url,
                    now,
                    channel_id,
                    relative_path,
                ),
            )
            action = "updated"

        self.conn.commit()
        return action

    def _upsert_channel(self, job: ImportJob, now: str) -> int:
        self.conn.execute(
            """
            INSERT INTO channels (channel_code, channel_name, channel_root_path, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(channel_code) DO UPDATE SET
                channel_name = excluded.channel_name,
                channel_root_path = excluded.channel_root_path,
                updated_at = excluded.updated_at
            """,
            (job.channel_code, job.channel_name, str(job.channel_root), now, now),
        )
        row = self.conn.execute(
            "SELECT id FROM channels WHERE channel_code = ?",
            (job.channel_code,),
        ).fetchone()
        if row is None:
            raise RuntimeError(f"Cannot upsert channel: {job.channel_name}")
        return int(row["id"])


class EmbeddedAssetLibraryImporter(QObject):
    """Importer dùng trực tiếp browser/log của app chính."""

    progress_changed = Signal(int, int)
    finished = Signal()

    def __init__(
        self,
        browser: BrowserController,
        log_callback,
        channels_root: Path = DEFAULT_CHANNELS_ROOT / "CFO Economics",
        *,
        page_wait_ms: int = 2500,
        delay_ms: int = 500,
        refresh: bool = False,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self.browser = browser
        self.log_callback = log_callback
        self.channels_root = channels_root
        self.page_wait_ms = page_wait_ms
        self.delay_ms = delay_ms
        self.refresh = refresh
        self.jobs: list[ImportJob] = []
        self.stats = ImportStats()
        self.db: AssetLibraryDB | None = None
        self.current_index = -1
        self.current_job: ImportJob | None = None
        self.report_rows: list[dict[str, str]] = []
        self.running = False
        self._stopping = False
        self._started_at = 0.0
        self._thumb_manager: QNetworkAccessManager | None = None
        self._active_thumb_reply: QNetworkReply | None = None
        self._page_waiting = False
        self._page_token = 0
        self._job_token = 0
        self._metadata_waiting = False

    def start(self) -> bool:
        if self.running:
            return False
        if not self.channels_root.is_dir():
            self._log("ERROR", f"Không tìm thấy thư mục kênh: {self.channels_root}")
            return False

        self.jobs, self.stats = scan_import_jobs(self.channels_root)
        self._log(
            "INFO",
            (
                f"Import DB: scan {self.stats.footage_dirs} thư mục footage, "
                f"{self.stats.manifest_files} manifest, {len(self.jobs)} asset match."
            ),
        )
        if self.stats.skipped_no_url or self.stats.skipped_no_file or self.stats.skipped_not_envato:
            self._log(
                "WARN",
                (
                    f"Import DB bỏ qua: no_url={self.stats.skipped_no_url}, "
                    f"no_file={self.stats.skipped_no_file}, non_envato={self.stats.skipped_not_envato}."
                ),
            )
        if not self.jobs:
            self._log("WARN", "Import DB: không có asset nào để import.")
            return False

        backup_database_if_needed(asset_library_db_path())
        self.db = AssetLibraryDB(asset_library_db_path())
        self.current_index = -1
        self.current_job = None
        self.report_rows = []
        self.running = True
        self._stopping = False
        self._started_at = time.monotonic()
        self.browser.load_finished.connect(self._on_page_loaded)
        self._log("INFO", f"Import DB: bắt đầu ghi vào {asset_library_db_path()}")
        self.progress_changed.emit(0, len(self.jobs))
        QTimer.singleShot(0, self._next_job)
        return True

    def stop(self) -> None:
        if not self.running:
            return
        self._stopping = True
        self._log("WARN", "Import DB: đang dừng.")
        self._abort_current_async_work()
        self._finish(cancelled=True)

    def _next_job(self) -> None:
        if self._stopping:
            self._finish(cancelled=True)
            return

        self.current_index += 1
        self.current_job = None
        self._job_token += 1
        token = self._job_token
        self._page_waiting = False
        self._metadata_waiting = False
        self._active_thumb_reply = None
        self.progress_changed.emit(self.current_index, len(self.jobs))

        if self.current_index >= len(self.jobs):
            self._finish(cancelled=False)
            return

        job = self.jobs[self.current_index]
        self.current_job = job

        if self.db and self.db.source_url_exists(job.source_provider, job.source_url) and not self.refresh:
            self._record(job, "skipped_existing", "source_url đã tồn tại")
            self._log("INFO", f"Import DB bỏ qua (đã có) {job.beat_id}: {job.asset_file.name}")
            QTimer.singleShot(0, self._next_job)
            return

        self._log(
            "INFO",
            f"Import DB {self.current_index + 1}/{len(self.jobs)}: mở {job.beat_id} | {job.source_url}",
        )
        QTimer.singleShot(60000, lambda token=token: self._on_job_timeout(token))
        if is_same_source_url(self.browser.current_url(), job.source_url):
            self._log("INFO", f"Import DB: browser đang ở sẵn {job.beat_id}, đọc DOM hiện tại.")
            QTimer.singleShot(self.page_wait_ms, lambda token=token: self._extract_metadata(token))
            return
        self._page_token += 1
        self._page_waiting = True
        QTimer.singleShot(30000, lambda token=self._page_token: self._on_page_load_timeout(token))
        self.browser.load_url(job.source_url)

    def _on_page_loaded(self, ok: bool) -> None:
        if not self.running or self.current_job is None:
            return
        if not self._page_waiting:
            return
        if not is_same_source_url(self.browser.current_url(), self.current_job.source_url):
            return
        self._page_waiting = False
        if not ok:
            self._fail_current("không tải được trang detail")
            QTimer.singleShot(0, self._next_job)
            return
        token = self._job_token
        QTimer.singleShot(self.page_wait_ms, lambda token=token: self._extract_metadata(token))

    def _on_page_load_timeout(self, token: int) -> None:
        if not self.running or self.current_job is None:
            return
        if token != self._page_token or not self._page_waiting:
            return
        self._page_waiting = False
        self._log("WARN", f"Import DB: page load timeout {self.current_job.beat_id}, thử đọc DOM hiện tại.")
        self._extract_metadata(self._job_token)

    def _extract_metadata(self, token: int) -> None:
        if not self._is_active_job(token):
            return
        self._metadata_waiting = True
        QTimer.singleShot(15000, lambda token=token: self._on_metadata_timeout(token))
        self.browser.run_javascript(
            DETAIL_METADATA_SCRIPT,
            lambda raw_result, token=token: self._on_metadata_extracted(token, raw_result),
        )

    def _on_metadata_extracted(self, token: int, raw_result: object) -> None:
        if not self._is_active_job(token):
            return
        self._metadata_waiting = False
        job = self.current_job
        metadata = parse_detail_metadata(raw_result)
        if not metadata.title:
            self._fail_current("không trích được tiêu đề trang detail")
            QTimer.singleShot(0, self._next_job)
            return
        if metadata.thumbnail_url:
            self._download_thumbnail(token, job, metadata)
            return
        self._log("WARN", f"Import DB: không tìm thấy thumbnail URL {job.beat_id}")
        thumb_path = save_thumbnail_from_local_image(job)
        self._save_import(token, job, metadata, thumb_path)

    def _on_metadata_timeout(self, token: int) -> None:
        if not self._is_active_job(token) or not self._metadata_waiting:
            return
        self._metadata_waiting = False
        self._abort_current_async_work()
        self._fail_current("quá thời gian trích metadata")
        QTimer.singleShot(0, self._next_job)

    def _download_thumbnail(self, token: int, job: ImportJob, metadata: DetailMetadata) -> None:
        if not self._is_active_job(token):
            return
        thumbnail_url = metadata.thumbnail_url
        request = QNetworkRequest(QUrl(thumbnail_url))
        request.setRawHeader(
            b"User-Agent",
            b"Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            b"(KHTML, like Gecko) Chrome/120.0 Safari/537.36",
        )
        request.setRawHeader(b"Accept", b"image/avif,image/webp,image/jpeg,image/png,image/*;q=0.8,*/*;q=0.5")
        self._thumb_manager = QNetworkAccessManager(self)
        reply_obj = self._thumb_manager.get(request)
        self._active_thumb_reply = reply_obj
        QTimer.singleShot(20000, lambda reply_obj=reply_obj: abort_reply_if_pending(reply_obj))
        reply_obj.finished.connect(
            lambda reply_obj=reply_obj, token=token, job=job, metadata=metadata, thumbnail_url=thumbnail_url: self._on_thumbnail_finished(
                token, reply_obj, job, metadata, thumbnail_url
            )
        )

    def _on_thumbnail_finished(
        self,
        token: int,
        reply_obj: QNetworkReply,
        job: ImportJob,
        metadata: DetailMetadata,
        thumbnail_url: str,
    ) -> None:
        if not self._is_active_job(token):
            try:
                reply_obj.deleteLater()
            except RuntimeError:
                pass
            return
        thumb_path: Path | None = None
        try:
            if reply_obj.error() == QNetworkReply.NetworkError.NoError:
                content_type = str(reply_obj.header(QNetworkRequest.KnownHeaders.ContentTypeHeader) or "")
                thumb_path = save_thumbnail(
                    job,
                    bytes(reply_obj.readAll()),
                    content_type=content_type,
                    source_url=thumbnail_url,
                )
                if thumb_path is None:
                    self._log("WARN", f"Import DB: thumb bytes không lưu được {job.beat_id} | type={content_type}")
            else:
                self._log("WARN", f"Import DB: không tải được thumb {job.beat_id} | {reply_obj.errorString()}")
        finally:
            reply_obj.deleteLater()
            self._active_thumb_reply = None

        if thumb_path is None:
            thumb_path = save_thumbnail_from_local_image(job)
        self._save_import(token, job, metadata, thumb_path)

    def _save_import(self, token: int, job: ImportJob, metadata: DetailMetadata, thumbnail_path: Path | None) -> None:
        if not self._is_active_job(token):
            return
        if self.db is None:
            self._fail_current("database chưa mở")
            QTimer.singleShot(0, self._next_job)
            return
        try:
            action = self.db.upsert_job(job, metadata, thumbnail_path)
        except Exception as exc:
            self._fail_current(str(exc))
        else:
            if action == "imported":
                self.stats.imported += 1
            else:
                self.stats.updated += 1
            self._record(job, action, metadata.title)
            thumb = f" | thumb={as_posix_relative(thumbnail_path, job.channel_root)}" if thumbnail_path else ""
            self._log("SUCCESS", f"Import DB {action}: {job.beat_id} | {metadata.title}{thumb}")
        QTimer.singleShot(self.delay_ms, self._next_job)

    def _is_active_job(self, token: int) -> bool:
        return self.running and self.current_job is not None and token == self._job_token

    def _on_job_timeout(self, token: int) -> None:
        if not self._is_active_job(token):
            return
        self._abort_current_async_work()
        self._fail_current("quá thời gian xử lý item")
        QTimer.singleShot(0, self._next_job)

    def _abort_current_async_work(self) -> None:
        self._page_waiting = False
        self._metadata_waiting = False
        self._job_token += 1
        try:
            self.browser.view.stop()
        except RuntimeError:
            pass
        if self._active_thumb_reply is not None:
            abort_reply_if_pending(self._active_thumb_reply)
            self._active_thumb_reply = None

    def _fail_current(self, reason: str) -> None:
        if self.current_job is None:
            return
        self.stats.failed += 1
        self._record(self.current_job, "failed", reason)
        self._log("ERROR", f"Import DB lỗi {self.current_job.beat_id}: {reason}")

    def _finish(self, cancelled: bool) -> None:
        if not self.running:
            return
        self._abort_current_async_work()
        self.running = False
        self.current_job = None
        try:
            self.browser.load_finished.disconnect(self._on_page_loaded)
        except (RuntimeError, TypeError):
            pass
        if self.db is not None:
            self.db.close()
            self.db = None
        report_path = write_report(self.report_rows)
        elapsed = time.monotonic() - self._started_at
        level = "WARN" if cancelled else "SUCCESS"
        label = "đã dừng" if cancelled else "hoàn tất"
        self._log(
            level,
            (
                f"Import DB {label}: imported={self.stats.imported}, "
                f"updated={self.stats.updated}, failed={self.stats.failed}, "
                f"elapsed={elapsed:.1f}s."
            ),
        )
        self._log("INFO", f"Báo cáo Import DB: {report_path}")
        self.progress_changed.emit(min(self.current_index + 1, len(self.jobs)), len(self.jobs))
        self.finished.emit()

    def _record(self, job: ImportJob, status: str, note: str) -> None:
        self.report_rows.append(
            {
                "status": status,
                "note": note,
                "channel": job.channel_name,
                "video_code": job.video_code,
                "beat_id": job.beat_id,
                "file_name": job.asset_file.name,
                "source_url": job.source_url,
            }
        )

    def _log(self, level: str, message: str) -> None:
        self.log_callback(level, message)


class ImportWindow(QWidget):
    def __init__(self, jobs: list[ImportJob], args: argparse.Namespace, stats: ImportStats) -> None:
        super().__init__()
        self.jobs = jobs
        self.args = args
        self.stats = stats
        self.db = AssetLibraryDB(asset_library_db_path())
        self.current_index = -1
        self.current_job: ImportJob | None = None
        self.started_at = time.monotonic()
        self.report_rows: list[dict[str, str]] = []
        self._page_waiting = False
        self._page_token = 0

        self.setWindowTitle("Import thư viện asset")
        icon = app_icon_path()
        if icon.is_file():
            self.setWindowIcon(QIcon(str(icon)))
        self.resize(1120, 760)

        self.status_label = QLabel("Sẵn sàng")
        self.progress = QProgressBar()
        self.progress.setRange(0, max(1, len(self.jobs)))
        self.log_view = QTextEdit()
        self.log_view.setReadOnly(True)
        self.browser_view = QWebEngineView()
        self.browser = BrowserController(self.browser_view, browser_profile_dir())
        self.browser.set_zoom_factor(0.45)
        self.browser.load_finished.connect(self._on_page_loaded)

        layout = QVBoxLayout(self)
        layout.addWidget(self.status_label)
        layout.addWidget(self.progress)
        layout.addWidget(self.browser_view, stretch=3)
        layout.addWidget(self.log_view, stretch=2)

        QTimer.singleShot(0, self._start)

    def _start(self) -> None:
        backup_database_if_needed(asset_library_db_path())
        self._log(f"DB: {asset_library_db_path()}")
        self._log(f"Jobs: {len(self.jobs)}")
        self._next_job()

    def _next_job(self) -> None:
        self.current_index += 1
        self.current_job = None
        self.progress.setValue(self.current_index)

        if self.current_index >= len(self.jobs):
            self._finish()
            return

        job = self.jobs[self.current_index]
        self.current_job = job
        self.status_label.setText(
            f"{self.current_index + 1}/{len(self.jobs)} - {job.video_code}/{job.asset_file.name}"
        )

        if self.db.source_url_exists(job.source_provider, job.source_url) and not self.args.refresh:
            self.stats.updated += 0
            self._record(job, "skipped_existing", "source_url đã tồn tại")
            self._log(f"BỎ QUA (đã có): {job.beat_id} | {job.source_url}")
            QTimer.singleShot(0, self._next_job)
            return

        self._log(f"MỞ {job.beat_id}: {job.source_url}")
        if is_same_source_url(self.browser.current_url(), job.source_url):
            self._log(f"INFO browser đang ở sẵn {job.beat_id}; đọc DOM hiện tại")
            QTimer.singleShot(int(self.args.page_wait_ms), self._extract_metadata)
            return
        self._page_token += 1
        self._page_waiting = True
        QTimer.singleShot(30000, lambda token=self._page_token: self._on_page_load_timeout(token))
        self.browser.load_url(job.source_url)

    def _on_page_loaded(self, ok: bool) -> None:
        if self.current_job is None:
            return
        self._page_waiting = False
        if not ok:
            self.stats.failed += 1
            self._record(self.current_job, "failed", "không tải được trang detail")
            self._log(f"LỖI tải trang: {self.current_job.beat_id}")
            QTimer.singleShot(0, self._next_job)
            return
        QTimer.singleShot(int(self.args.page_wait_ms), self._extract_metadata)

    def _on_page_load_timeout(self, token: int) -> None:
        if self.current_job is None:
            return
        if token != self._page_token or not self._page_waiting:
            return
        self._page_waiting = False
        self._log(f"WARN quá thời gian tải trang: {self.current_job.beat_id}; đọc DOM hiện tại")
        self._extract_metadata()

    def _extract_metadata(self) -> None:
        self.browser.run_javascript(DETAIL_METADATA_SCRIPT, self._on_metadata_extracted)

    def _on_metadata_extracted(self, raw_result: object) -> None:
        job = self.current_job
        if job is None:
            return

        metadata = parse_detail_metadata(raw_result)
        if not metadata.title:
            self.stats.failed += 1
            self._record(job, "failed", "không trích được tiêu đề trang detail")
            self._log(f"LỖI metadata: {job.beat_id} | không có tiêu đề")
            QTimer.singleShot(0, self._next_job)
            return

        if metadata.thumbnail_url:
            self._download_thumbnail(job, metadata)
        else:
            self._log(f"WARN không tìm thấy URL thumbnail: {job.beat_id}")
            self._save_import(job, metadata, None)

    def _download_thumbnail(self, job: ImportJob, metadata: DetailMetadata) -> None:
        thumbnail_url = metadata.thumbnail_url
        request = QNetworkRequest(QUrl(thumbnail_url))
        request.setRawHeader(
            b"User-Agent",
            b"Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            b"(KHTML, like Gecko) Chrome/120.0 Safari/537.36",
        )
        request.setRawHeader(b"Accept", b"image/avif,image/webp,image/jpeg,image/png,image/*;q=0.8,*/*;q=0.5")
        # QWebEngineProfile không tải được bytes tùy ý, nên dùng network stack mặc định
        # của Qt qua một manager local nhỏ. Manager này kế thừa proxy của app.
        manager = QNetworkAccessManager(self)
        reply_obj = manager.get(request)
        QTimer.singleShot(20000, lambda reply_obj=reply_obj: abort_reply_if_pending(reply_obj))
        reply_obj.finished.connect(
            lambda reply_obj=reply_obj, manager=manager, job=job, metadata=metadata, thumbnail_url=thumbnail_url: self._on_thumbnail_finished(
                reply_obj, manager, job, metadata, thumbnail_url
            )
        )

    def _on_thumbnail_finished(
        self,
        reply_obj,
        manager,
        job: ImportJob,
        metadata: DetailMetadata,
        thumbnail_url: str,
    ) -> None:
        del manager
        thumb_path: Path | None = None
        try:
            if reply_obj.error() == QNetworkReply.NetworkError.NoError:
                data = bytes(reply_obj.readAll())
                content_type = str(reply_obj.header(QNetworkRequest.KnownHeaders.ContentTypeHeader) or "")
                thumb_path = save_thumbnail(job, data, content_type=content_type, source_url=thumbnail_url)
                if thumb_path:
                    self._log(f"THUMB {job.beat_id}: {as_posix_relative(thumb_path, job.channel_root)}")
                else:
                    self._log(f"WARN không lưu được thumbnail: {job.beat_id} | type={content_type}")
            else:
                self._log(f"WARN tải thumbnail lỗi: {job.beat_id} | {reply_obj.errorString()}")
        finally:
            reply_obj.deleteLater()

        if thumb_path is None:
            thumb_path = save_thumbnail_from_local_image(job)
        self._save_import(job, metadata, thumb_path)

    def _save_import(self, job: ImportJob, metadata: DetailMetadata, thumbnail_path: Path | None) -> None:
        try:
            action = self.db.upsert_job(job, metadata, thumbnail_path)
        except Exception as exc:
            self.stats.failed += 1
            self._record(job, "failed", str(exc))
            self._log(f"LỖI db: {job.beat_id} | {exc}")
        else:
            if action == "imported":
                self.stats.imported += 1
            else:
                self.stats.updated += 1
            self._record(job, action, metadata.title)
            duration = f" | duration={metadata.duration_seconds}s" if metadata.duration_seconds is not None else ""
            self._log(f"{action.upper()} {job.beat_id}: {metadata.title}{duration}")
        QTimer.singleShot(int(self.args.delay_ms), self._next_job)

    def _finish(self) -> None:
        self.progress.setValue(len(self.jobs))
        elapsed = time.monotonic() - self.started_at
        report_path = write_report(self.report_rows)
        self._log(
            f"XONG imported={self.stats.imported}, updated={self.stats.updated}, "
            f"failed={self.stats.failed}, elapsed={elapsed:.1f}s"
        )
        self._log(f"Báo cáo: {report_path}")
        self.status_label.setText("Xong")
        self.db.close()

    def _record(self, job: ImportJob, status: str, note: str) -> None:
        self.report_rows.append(
            {
                "status": status,
                "note": note,
                "channel": job.channel_name,
                "video_code": job.video_code,
                "beat_id": job.beat_id,
                "file_name": job.asset_file.name,
                "source_url": job.source_url,
            }
        )

    def _log(self, message: str) -> None:
        stamp = datetime.now().strftime("%H:%M:%S")
        self.log_view.append(f"{stamp} {message}")
        print(f"{stamp} {message}")


def asset_library_db_path() -> Path:
    return user_data_dir() / DB_NAME


def backup_database_if_needed(db_path: Path) -> None:
    if not db_path.is_file():
        return
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    backup_path = db_path.with_name(f"{db_path.stem}_{stamp}.bak{db_path.suffix}")
    shutil.copy2(db_path, backup_path)


def scan_import_jobs(channels_root: Path, limit: int = 0) -> tuple[list[ImportJob], ImportStats]:
    stats = ImportStats()
    jobs: list[ImportJob] = []
    footage_dirs = sorted(path for path in channels_root.rglob("footage") if path.is_dir())
    stats.footage_dirs = len(footage_dirs)

    for footage_dir in footage_dirs:
        manifest_paths = find_download_manifests(footage_dir)
        if not manifest_paths:
            continue
        stats.manifest_files += len(manifest_paths)

        video_dir = footage_dir.parent
        channel_root = video_dir.parent
        channel_name = channel_root.name
        channel_code = normalize_code(channel_name)
        video_code = video_dir.name
        asset_by_beat = index_asset_files_by_beat(footage_dir)

        for manifest_path in manifest_paths:
            for entry in read_manifest_entries(manifest_path):
                stats.manifest_entries += 1
                if not entry.source_url:
                    stats.skipped_no_url += 1
                    continue
                source_provider = detect_source_provider(entry.source_url)
                if source_provider != "envato":
                    stats.skipped_not_envato += 1
                    continue
                asset_file = asset_by_beat.get(entry.beat_id.upper())
                if asset_file is None:
                    stats.skipped_no_file += 1
                    continue

                jobs.append(
                    ImportJob(
                        channel_code=channel_code,
                        channel_name=channel_name,
                        channel_root=channel_root,
                        video_code=video_code,
                        footage_dir=footage_dir,
                        asset_file=asset_file,
                        manifest_entry=entry,
                        asset_type=detect_asset_type(entry.source_url, asset_file),
                        source_provider=source_provider,
                    )
                )
                stats.matched_jobs += 1
                if limit and len(jobs) >= limit:
                    return jobs, stats

    return jobs, stats


def read_manifest_entries(manifest_path: Path) -> list[ManifestEntry]:
    entries: list[ManifestEntry] = []
    try:
        lines = manifest_path.read_text(encoding="utf-8-sig").splitlines()
    except UnicodeDecodeError:
        lines = manifest_path.read_text(encoding="utf-8", errors="ignore").splitlines()

    for line in lines:
        parts = [part.strip() for part in line.split("|")]
        if len(parts) < 3:
            continue
        beat_id = parts[0].upper()
        short_title = parts[1]
        source_url = normalize_source_url(parts[-1])
        if not BEAT_PREFIX_RE.match(f"{beat_id}_"):
            continue
        entries.append(ManifestEntry(beat_id=beat_id, short_title=short_title, source_url=source_url))
    return entries


def find_download_manifests(footage_dir: Path) -> list[Path]:
    paths: dict[str, Path] = {}
    for pattern in MANIFEST_PATTERNS:
        for path in footage_dir.glob(pattern):
            if path.is_file():
                paths[str(path).lower()] = path
    return sorted(paths.values())


def index_asset_files_by_beat(footage_dir: Path) -> dict[str, Path]:
    by_beat: dict[str, Path] = {}
    for path in sorted(footage_dir.iterdir()):
        if not path.is_file() or path.suffix.lower() not in MEDIA_EXTENSIONS:
            continue
        match = BEAT_PREFIX_RE.match(path.name)
        if not match:
            continue
        beat_id = match.group(1).upper()
        by_beat.setdefault(beat_id, path)
    return by_beat


def normalize_source_url(url: str) -> str:
    clean_url = str(url or "").strip()
    if not clean_url:
        return ""
    parts = urlsplit(clean_url)
    if parts.scheme in {"http", "https"} and parts.netloc:
        return urlunsplit((parts.scheme, parts.netloc, parts.path.rstrip("/"), "", ""))
    return ""


def is_same_source_url(left: str, right: str) -> bool:
    return normalize_source_url(left) == normalize_source_url(right)


def build_thumb_path(job: ImportJob, extension: str = ".jpg") -> Path:
    return job.footage_dir / "thumbs" / f"{job.asset_file.stem}{extension}"


def detect_source_provider(source_url: str) -> str:
    host = urlsplit(source_url).netloc.lower()
    if host.endswith("envato.com"):
        return "envato"
    return ""


def detect_asset_type(source_url: str, asset_file: Path) -> str:
    path = urlsplit(source_url).path.lower()
    if "/photos/" in path or asset_file.suffix.lower() in IMAGE_EXTENSIONS:
        return "photos"
    return "stock-video"


def normalize_code(value: str) -> str:
    normalized = unicodedata.normalize("NFKD", value)
    ascii_text = normalized.encode("ascii", "ignore").decode("ascii")
    code = re.sub(r"[^a-zA-Z0-9]+", "", ascii_text).lower()
    return code or "channel"


def as_posix_relative(path: Path | None, root: Path) -> str:
    if path is None:
        return ""
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return path.as_posix()


def parse_detail_metadata(raw_result: object) -> DetailMetadata:
    if isinstance(raw_result, str):
        try:
            payload = json.loads(raw_result)
        except json.JSONDecodeError:
            payload = {}
    elif isinstance(raw_result, dict):
        payload = raw_result
    else:
        payload = {}
    duration = payload.get("duration_seconds")
    try:
        duration_seconds = float(duration) if duration is not None else None
    except (TypeError, ValueError):
        duration_seconds = None
    return DetailMetadata(
        title=str(payload.get("title") or "").strip(),
        description=str(payload.get("description") or "").strip(),
        thumbnail_url=str(payload.get("thumbnail_url") or "").strip(),
        duration_seconds=duration_seconds,
    )


def save_thumbnail(
    job: ImportJob,
    data: bytes,
    *,
    content_type: str = "",
    source_url: str = "",
) -> Path | None:
    if not data:
        return None
    pillow_path = save_thumbnail_with_pillow(job, data)
    if pillow_path:
        return pillow_path
    pixmap = QPixmap()
    if pixmap.loadFromData(data):
        return save_pixmap_thumbnail(job, pixmap)
    return save_raw_thumbnail(job, data, content_type=content_type, source_url=source_url)


def save_thumbnail_with_pillow(job: ImportJob, data: bytes) -> Path | None:
    try:
        from io import BytesIO

        from PIL import Image
    except Exception:
        return None

    try:
        with Image.open(BytesIO(data)) as image:
            image.load()
            if image.mode not in {"RGB", "L"}:
                image = image.convert("RGB")
            elif image.mode == "L":
                image = image.convert("RGB")
            image.thumbnail((640, 360), Image.Resampling.LANCZOS)
            thumb_path = build_thumb_path(job, ".jpg")
            thumb_path.parent.mkdir(parents=True, exist_ok=True)
            image.save(thumb_path, "JPEG", quality=88, optimize=True)
    except Exception:
        return None
    cleanup_sibling_thumbnails(thumb_path)
    return thumb_path


def save_thumbnail_from_local_image(job: ImportJob) -> Path | None:
    if job.asset_file.suffix.lower() not in IMAGE_EXTENSIONS:
        return None
    pixmap = QPixmap(str(job.asset_file))
    if pixmap.isNull():
        return None
    return save_pixmap_thumbnail(job, pixmap)


def save_pixmap_thumbnail(job: ImportJob, pixmap: QPixmap) -> Path | None:
    thumb_path = build_thumb_path(job, ".jpg")
    thumb_path.parent.mkdir(parents=True, exist_ok=True)
    scaled = pixmap.scaled(640, 360, Qt.KeepAspectRatio, Qt.SmoothTransformation)
    if not scaled.save(str(thumb_path), "JPG", 88):
        return None
    cleanup_sibling_thumbnails(thumb_path)
    return thumb_path


def save_raw_thumbnail(
    job: ImportJob,
    data: bytes,
    *,
    content_type: str = "",
    source_url: str = "",
) -> Path | None:
    if not looks_like_image(data, content_type):
        return None
    extension = detect_thumbnail_extension(data, content_type, source_url)
    thumb_path = build_thumb_path(job, extension)
    thumb_path.parent.mkdir(parents=True, exist_ok=True)
    thumb_path.write_bytes(data)
    cleanup_sibling_thumbnails(thumb_path)
    return thumb_path


def cleanup_sibling_thumbnails(kept_path: Path) -> None:
    for extension in (".jpg", ".jpeg", ".png", ".webp", ".avif"):
        candidate = kept_path.with_suffix(extension)
        if candidate == kept_path or not candidate.exists():
            continue
        try:
            candidate.unlink()
        except OSError:
            continue


def looks_like_image(data: bytes, content_type: str = "") -> bool:
    if content_type.lower().startswith("image/"):
        return True
    return has_image_magic(data)


def has_image_magic(data: bytes) -> bool:
    return (
        data.startswith(b"\xff\xd8")
        or data.startswith(b"\x89PNG\r\n\x1a\n")
        or (data.startswith(b"RIFF") and data[8:12] == b"WEBP")
        or b"ftypavif" in data[:32]
    )


def detect_thumbnail_extension(data: bytes, content_type: str = "", source_url: str = "") -> str:
    lower_type = content_type.lower()
    if "jpeg" in lower_type or "jpg" in lower_type:
        return ".jpg"
    if "png" in lower_type:
        return ".png"
    if "webp" in lower_type:
        return ".webp"
    if "avif" in lower_type:
        return ".avif"
    if data.startswith(b"\xff\xd8"):
        return ".jpg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return ".webp"
    if b"ftypavif" in data[:32]:
        return ".avif"
    suffix = Path(urlsplit(source_url).path).suffix.lower()
    if suffix in {".jpg", ".jpeg", ".png", ".webp", ".avif"}:
        return ".jpg" if suffix == ".jpeg" else suffix
    return ".jpg"


def abort_reply_if_pending(reply_obj: QNetworkReply) -> None:
    try:
        if not reply_obj.isFinished():
            reply_obj.abort()
    except RuntimeError:
        return


def write_report(rows: list[dict[str, str]]) -> Path:
    report_dir = user_data_dir() / REPORT_DIR_NAME
    report_dir.mkdir(parents=True, exist_ok=True)
    report_path = report_dir / f"asset_import_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"
    fieldnames = ["status", "note", "channel", "video_code", "beat_id", "file_name", "source_url"]
    with report_path.open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)
    return report_path


def print_scan_summary(stats: ImportStats, jobs: list[ImportJob]) -> None:
    print(f"Thư mục footage: {stats.footage_dirs}")
    print(f"File manifest: {stats.manifest_files}")
    print(f"Dòng manifest: {stats.manifest_entries}")
    print(f"Job khớp: {stats.matched_jobs}")
    print(f"Bỏ qua do không có URL: {stats.skipped_no_url}")
    print(f"Bỏ qua do không có file local: {stats.skipped_no_file}")
    print(f"Bỏ qua do không phải Envato: {stats.skipped_not_envato}")
    if jobs:
        print("Ví dụ:")
        for job in jobs[:5]:
            print(f"  {job.channel_name}/{job.video_code}/{job.asset_file.name} -> {job.source_url}")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Import các asset đã tải trước đây vào asset library SQLite.")
    parser.add_argument("--channels-root", default=str(DEFAULT_CHANNELS_ROOT), help="Thư mục gốc chứa các thư mục kênh.")
    parser.add_argument("--apply", action="store_true", help="Ghi dòng vào DB và lưu file thumbnail. Không có cờ này thì chỉ quét.")
    parser.add_argument("--limit", type=int, default=0, help="Số asset khớp tối đa cần xử lý (tùy chọn).")
    parser.add_argument("--refresh", action="store_true", help="Làm mới các dòng có source_url đã tồn tại.")
    parser.add_argument("--page-wait-ms", type=int, default=2500, help="Thời gian chờ thêm sau mỗi lần tải trang detail.")
    parser.add_argument("--delay-ms", type=int, default=500, help="Khoảng nghỉ giữa các job import.")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    channels_root = Path(args.channels_root)
    if not channels_root.is_dir():
        print(f"Thư mục kênh gốc không tồn tại: {channels_root}")
        return 2

    jobs, stats = scan_import_jobs(channels_root, args.limit)
    print_scan_summary(stats, jobs)
    if not args.apply:
        print("Chỉ chạy dry-run. Thêm --apply để mở trang detail Envato và ghi database.")
        return 0
    if not jobs:
        print("Không có job khớp để import.")
        return 0

    settings = load_settings()
    proxy_text = apply_app_proxy(settings)
    print(f"Proxy: {proxy_summary(settings)} ({proxy_text})")

    app = QApplication(sys.argv)
    window = ImportWindow(jobs, args, stats)
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
