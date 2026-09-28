"""SQLite asset library used to avoid downloading duplicate assets."""

from __future__ import annotations

import re
import sqlite3
import unicodedata
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from app.paths import user_data_dir
from features.footage.domain.models import StockCandidate
from features.footage.domain.source_provider import normalize_source_url, resolve_source_provider


DB_NAME = "asset_library.sqlite3"


@dataclass(frozen=True)
class AssetRecord:
    id: int
    channel_root_path: str
    source_provider: str
    source_url: str
    relative_path: str
    file_name: str

    @property
    def absolute_path(self) -> Path:
        return Path(self.channel_root_path) / self.relative_path


class AssetLibrary:
    """Small DB facade for the asset library."""

    def __init__(self, db_path: str | Path | None = None) -> None:
        self.db_path = Path(db_path) if db_path else asset_library_db_path()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        # timeout dài hơn mặc định (5s) + WAL: nhiều candidate tải song song hoặc
        # bước lưu thumbnail chạy trước khi ghi DB có thể khiến 2 connection SQLite
        # tranh chấp khóa cùng lúc; WAL cho phép đọc/ghi không chặn nhau.
        self.conn = sqlite3.connect(str(self.db_path), timeout=30.0)
        self.conn.execute("PRAGMA journal_mode=WAL")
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

    def find_by_source(self, source_provider: str, source_url: str) -> AssetRecord | None:
        provider = str(source_provider or "").strip()
        url = normalize_source_url(source_url)
        if not provider or not url:
            return None
        row = self.conn.execute(
            """
            SELECT
                assets.id,
                channels.channel_root_path,
                assets.source_provider,
                assets.source_url,
                assets.relative_path,
                assets.file_name
            FROM assets
            JOIN channels ON channels.id = assets.channel_id
            WHERE assets.source_provider = ? AND assets.source_url = ?
            LIMIT 1
            """,
            (provider, url),
        ).fetchone()
        if row is None:
            return None
        return AssetRecord(
            id=int(row["id"]),
            channel_root_path=str(row["channel_root_path"] or ""),
            source_provider=str(row["source_provider"] or ""),
            source_url=str(row["source_url"] or ""),
            relative_path=str(row["relative_path"] or ""),
            file_name=str(row["file_name"] or ""),
        )

    def upsert_downloaded_asset(
        self,
        *,
        candidate: StockCandidate,
        csv_path: str | Path,
        asset_path: str | Path,
        thumbnail_path: str | Path | None = None,
    ) -> AssetRecord:
        source_url = normalize_source_url(candidate.item_url)
        source_provider = resolve_source_provider(candidate, source_url)
        if not source_provider or not source_url:
            raise ValueError("Không xác định được source_provider/source_url của asset")

        csv_file = Path(csv_path).resolve()
        asset_file = Path(asset_path).resolve()
        channel_root = channel_root_from_csv(csv_file)
        channel_id = self._upsert_channel(channel_root)
        relative_path = as_posix_relative(asset_file, channel_root)
        relative_thumb = as_posix_relative(Path(thumbnail_path), channel_root) if thumbnail_path else ""
        metadata = candidate.raw_metadata.get("detail_metadata", {}) if isinstance(candidate.raw_metadata, dict) else {}
        title = str(metadata.get("title") or candidate.title or "").strip()
        description = str(metadata.get("description") or "").strip()
        duration_seconds = parse_duration_seconds(metadata.get("duration_seconds") or candidate.duration)
        file_size_mb = round(asset_file.stat().st_size / 1024 / 1024, 3) if asset_file.is_file() else 0.0
        now = datetime.now().isoformat(timespec="seconds")

        existing = self.conn.execute(
            "SELECT id FROM assets WHERE source_provider = ? AND source_url = ? LIMIT 1",
            (source_provider, source_url),
        ).fetchone()
        if existing is not None:
            self.conn.execute(
                """
                UPDATE assets
                SET channel_id = ?,
                    video_code = ?,
                    asset_type = ?,
                    file_name = ?,
                    title = ?,
                    description = ?,
                    thumbnail_path = CASE WHEN ? != '' THEN ? ELSE thumbnail_path END,
                    duration_seconds = COALESCE(?, duration_seconds),
                    file_size_mb = ?,
                    relative_path = ?,
                    updated_at = ?
                WHERE id = ?
                """,
                (
                    channel_id,
                    csv_file.parent.name,
                    candidate.item_type,
                    asset_file.name,
                    title,
                    description,
                    relative_thumb,
                    relative_thumb,
                    duration_seconds,
                    file_size_mb,
                    relative_path,
                    now,
                    int(existing["id"]),
                ),
            )
        else:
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
                    csv_file.parent.name,
                    candidate.item_type,
                    asset_file.name,
                    title,
                    description,
                    relative_thumb,
                    duration_seconds,
                    file_size_mb,
                    relative_path,
                    source_provider,
                    source_url,
                    now,
                    now,
                ),
            )
        self.conn.commit()
        record = self.find_by_source(source_provider, source_url)
        if record is None:
            raise RuntimeError("Không đọc lại được asset vừa ghi vào DB")
        return record

    def _upsert_channel(self, channel_root: Path) -> int:
        now = datetime.now().isoformat(timespec="seconds")
        channel_name = channel_root.name
        channel_code = normalize_code(channel_name)
        self.conn.execute(
            """
            INSERT INTO channels (channel_code, channel_name, channel_root_path, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(channel_code) DO UPDATE SET
                channel_name = excluded.channel_name,
                channel_root_path = excluded.channel_root_path,
                updated_at = excluded.updated_at
            """,
            (channel_code, channel_name, str(channel_root), now, now),
        )
        row = self.conn.execute("SELECT id FROM channels WHERE channel_code = ?", (channel_code,)).fetchone()
        if row is None:
            raise RuntimeError(f"Không tạo được channel trong DB: {channel_name}")
        return int(row["id"])


def asset_library_db_path() -> Path:
    return user_data_dir() / DB_NAME






def channel_root_from_csv(csv_path: str | Path) -> Path:
    return Path(csv_path).resolve().parent.parent


def as_posix_relative(path: Path, root: Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return path.resolve().as_posix()


def normalize_code(value: str) -> str:
    normalized = unicodedata.normalize("NFKD", value)
    ascii_text = normalized.encode("ascii", "ignore").decode("ascii")
    code = re.sub(r"[^a-zA-Z0-9]+", "", ascii_text).lower()
    return code or "channel"


def parse_duration_seconds(value: object) -> float | None:
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value or "").strip().lower()
    if not text:
        return None
    clock = re.search(r"\b(\d+):(\d{2})\b", text)
    if clock:
        return float(int(clock.group(1)) * 60 + int(clock.group(2)))
    seconds = re.search(r"(\d+(?:\.\d+)?)\s*sec", text)
    if seconds:
        return float(seconds.group(1))
    minutes = re.search(r"(\d+(?:\.\d+)?)\s*min", text)
    if minutes:
        return float(minutes.group(1)) * 60
    return None
