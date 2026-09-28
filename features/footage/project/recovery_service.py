"""Save and restore selected footage cards for each CSV project."""

from __future__ import annotations

import hashlib
import json
import os
import re
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from app.constants import APP_NAME, APP_VERSION
from app.paths import recovery_dir
from features.footage.domain.models import SearchInputRow, StockCandidate


RECOVERY_SCHEMA_VERSION = 1
MAX_RECOVERY_FILES = 20


@dataclass(frozen=True)
class RecoveryLoadResult:
    """Loaded recovery state for the current CSV."""

    path: Path
    project_hash: str
    candidates: list[StockCandidate]
    candidate_pools_by_row_id: dict[str, list[StockCandidate]]
    rejected_candidate_ids_by_row_id: dict[str, set[str]]
    codex_session_id: str = ""


def csv_project_hash(csv_path: str | Path) -> str:
    """Stable project hash based on CSV path only.

    The app writes provider/path back to the CSV while running. If the content hash
    is part of the recovery filename, every save after a CSV update forks recovery
    into a new file and older selected cards become hard to restore.
    """
    return hashlib.sha256(str(Path(csv_path).resolve()).encode("utf-8")).hexdigest()[:20]


def recovery_path_for_csv(csv_path: str | Path) -> Path:
    """Recovery file path for the current CSV."""
    return recovery_dir() / f"{csv_project_hash(csv_path)}.json"


def build_csv_fingerprint(csv_path: str | Path) -> dict[str, Any]:
    """Return metadata for diagnostics; content hash is not used for matching."""
    path = Path(csv_path).resolve()
    stat = path.stat()
    content = path.read_bytes()
    return {
        "path": str(path),
        "size": stat.st_size,
        "mtime_ns": stat.st_mtime_ns,
        "content_sha256": hashlib.sha256(content).hexdigest(),
    }


def row_recovery_key(row: SearchInputRow) -> str:
    """Stable row key that does not change when the tool writes CSV path/provider."""
    raw = json.dumps(_row_identity_payload(row), ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def row_allows_recovery(row: SearchInputRow) -> bool:
    """Compatibility helper for older callers/tests."""
    return bool(str(getattr(row, "path", "") or "").strip())


def legacy_row_recovery_key(row: SearchInputRow) -> str:
    """Older key that did not include asset_id/path."""
    payload = {
        "row_number": row.row_number,
        "beat_id": row.beat_id,
        "visual_query": row.visual_query,
        "avoid": row.avoid,
    }
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _path_row_recovery_key(row: SearchInputRow) -> str:
    """Previous key shape that included path; used only to read old recovery files."""
    payload = {
        "row_number": row.row_number,
        "asset_id": row.asset_id or row.beat_id,
        "visual_query": row.visual_query,
        "avoid": row.avoid,
        "path": str(getattr(row, "path", "") or "").strip(),
    }
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _row_identity_payload(row: SearchInputRow) -> dict[str, Any]:
    return {
        "row_number": row.row_number,
        "asset_id": row.asset_id or row.beat_id,
        "beat_id": row.beat_id,
        "visual_query": row.visual_query,
        "avoid": row.avoid,
    }


def _paths_match(left: object, right: object) -> bool:
    return str(left or "").strip().casefold() == str(right or "").strip().casefold()


def load_recovery(csv_path: str | Path, rows: list[SearchInputRow]) -> RecoveryLoadResult | None:
    """Load selected cards and candidate pools for the current CSV path."""
    path = recovery_path_for_csv(csv_path)
    project_hash = csv_project_hash(csv_path)
    current_fingerprint = build_csv_fingerprint(csv_path)
    data = _load_recovery_data_for_csv(csv_path, current_fingerprint["path"])
    if data is None:
        return None

    saved_by_row_key = _items_by_row_key(data.get("selected_candidates", []))
    pools_by_row_key = _items_by_row_key(data.get("candidate_pools", []))
    candidates: list[StockCandidate] = []
    candidate_pools_by_row_id: dict[str, list[StockCandidate]] = {}
    rejected_candidate_ids_by_row_id: dict[str, set[str]] = {}

    for row in rows:
        item = _lookup_row_item(saved_by_row_key, row)
        if item:
            candidate_data = item.get("candidate") if isinstance(item.get("candidate"), dict) else {}
            candidate = _candidate_from_recovery(candidate_data, row)
            if candidate:
                if not str(row.path or "").strip() and candidate.path:
                    row.path = candidate.path
                if not str(row.provider or "").strip() and candidate.provider:
                    row.provider = candidate.provider
                candidates.append(candidate)

        pool_item = _lookup_row_item(pools_by_row_key, row)
        if not pool_item:
            continue
        raw_pool = pool_item.get("candidates") if isinstance(pool_item.get("candidates"), list) else []
        pool = [
            candidate
            for candidate in (
                _candidate_from_recovery(candidate_data, row)
                for candidate_data in raw_pool
                if isinstance(candidate_data, dict)
            )
            if candidate is not None
        ]
        if pool:
            candidate_pools_by_row_id[row.row_id] = pool
        rejected_candidate_ids_by_row_id[row.row_id] = set(
            str(candidate_id)
            for candidate_id in pool_item.get("rejected_candidate_ids", [])
            if str(candidate_id).strip()
        )

    return RecoveryLoadResult(
        path=path,
        project_hash=project_hash,
        candidates=candidates,
        candidate_pools_by_row_id=candidate_pools_by_row_id,
        rejected_candidate_ids_by_row_id=rejected_candidate_ids_by_row_id,
        codex_session_id=str(data.get("codex_session_id") or "").strip(),
    )


def save_recovery(
    csv_path: str | Path,
    rows: list[SearchInputRow],
    candidates: list[StockCandidate],
    candidate_pools_by_row_id: dict[str, list[StockCandidate]] | None = None,
    rejected_candidate_ids_by_row_id: dict[str, set[str]] | None = None,
    codex_session_id: str = "",
) -> Path:
    """Atomically save recovery, merging with older state for the same CSV path."""
    path = recovery_path_for_csv(csv_path)
    rows_by_id = {row.row_id: row for row in rows}
    rows_by_key = _rows_by_any_recovery_key(rows)
    candidate_pools_by_row_id = candidate_pools_by_row_id or {}
    rejected_candidate_ids_by_row_id = rejected_candidate_ids_by_row_id or {}
    current_fingerprint = build_csv_fingerprint(csv_path)
    existing = _load_recovery_data_for_csv(csv_path, current_fingerprint["path"]) or {}
    selected_by_key = _normalise_existing_selected(existing.get("selected_candidates", []), rows_by_key)
    pools_by_key = _normalise_existing_pools(existing.get("candidate_pools", []), rows_by_key)

    for candidate in candidates:
        row = rows_by_id.get(candidate.source_row_id)
        if not row:
            continue
        selected_by_key[row_recovery_key(row)] = {
            "row_key": row_recovery_key(row),
            "row_number": row.row_number,
            "beat_id": row.beat_id,
            "asset_id": row.asset_id,
            "saved_at": datetime.now().isoformat(timespec="seconds"),
            "candidate": _candidate_to_recovery(candidate),
        }

    for row in rows:
        pool = candidate_pools_by_row_id.get(row.row_id, [])
        rejected_ids = sorted(rejected_candidate_ids_by_row_id.get(row.row_id, set()))
        if not pool and not rejected_ids:
            continue
        pools_by_key[row_recovery_key(row)] = {
            "row_key": row_recovery_key(row),
            "row_number": row.row_number,
            "beat_id": row.beat_id,
            "asset_id": row.asset_id,
            "saved_at": datetime.now().isoformat(timespec="seconds"),
            "rejected_candidate_ids": rejected_ids,
            "candidates": [_candidate_to_recovery(candidate) for candidate in pool],
        }

    selected_items = sorted(selected_by_key.values(), key=lambda item: int(item.get("row_number") or 0))
    pool_items = sorted(pools_by_key.values(), key=lambda item: int(item.get("row_number") or 0))
    payload = {
        "schema_version": RECOVERY_SCHEMA_VERSION,
        "app": APP_NAME,
        "app_version": APP_VERSION,
        "project_hash": csv_project_hash(csv_path),
        "csv_fingerprint": current_fingerprint,
        "updated_at": datetime.now().isoformat(timespec="seconds"),
        "codex_session_id": codex_session_id or str(existing.get("codex_session_id") or ""),
        "selected_candidates": selected_items,
        "candidate_pools": pool_items,
    }

    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(".json.tmp")
    tmp_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    os.replace(tmp_path, path)
    cleanup_old_recoveries()
    return path


def clear_recovery(csv_path: str | Path) -> None:
    """Delete all recovery files associated with the current CSV path."""
    current_path = str(Path(csv_path).resolve())
    for path in _recovery_paths_for_csv(csv_path, current_path):
        try:
            path.unlink()
        except FileNotFoundError:
            continue


def cleanup_old_recoveries(max_files: int = MAX_RECOVERY_FILES) -> None:
    """Keep recent recovery files so the data directory does not grow forever."""
    files = sorted(recovery_dir().glob("*.json"), key=lambda item: item.stat().st_mtime, reverse=True)
    for path in files[max_files:]:
        try:
            path.unlink()
        except OSError:
            continue


def _load_recovery_data_for_csv(csv_path: str | Path, current_path: str) -> dict[str, Any] | None:
    merged: dict[str, Any] | None = None
    for path in _recovery_paths_for_csv(csv_path, current_path):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if data.get("schema_version") != RECOVERY_SCHEMA_VERSION:
            continue
        saved_fingerprint = data.get("csv_fingerprint") if isinstance(data.get("csv_fingerprint"), dict) else {}
        if saved_fingerprint.get("path") != current_path:
            continue
        merged = _merge_recovery_data(merged, data)
    return merged


def _recovery_paths_for_csv(csv_path: str | Path, current_path: str) -> list[Path]:
    stable_path = recovery_path_for_csv(csv_path)
    paths = [stable_path]
    for path in sorted(recovery_dir().glob("*.json"), key=lambda item: item.stat().st_mtime):
        if path == stable_path:
            continue
        if _peek_fingerprint_path(path) == current_path:
            paths.append(path)
    return paths


_FINGERPRINT_PATH_PATTERN = re.compile(r'"csv_fingerprint"\s*:\s*\{\s*"path"\s*:\s*("(?:[^"\\]|\\.)*")')
_PEEK_BYTES = 8192


def _peek_fingerprint_path(path: Path) -> str | None:
    """Đọc csv_fingerprint.path từ đầu file thay vì parse cả file recovery (có file vài chục MB).

    save_recovery ghi csv_fingerprint ngay đầu file; file không khớp mẫu thì mới parse toàn bộ.
    """
    try:
        with path.open("r", encoding="utf-8") as handle:
            head = handle.read(_PEEK_BYTES)
    except (OSError, UnicodeDecodeError):
        return None
    match = _FINGERPRINT_PATH_PATTERN.search(head)
    if match:
        try:
            return json.loads(match.group(1))
        except json.JSONDecodeError:
            return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    saved_fingerprint = data.get("csv_fingerprint") if isinstance(data.get("csv_fingerprint"), dict) else {}
    return saved_fingerprint.get("path")


def _merge_recovery_data(base: dict[str, Any] | None, incoming: dict[str, Any]) -> dict[str, Any]:
    if base is None:
        base = dict(incoming)
        base["selected_candidates"] = list(incoming.get("selected_candidates", []))
        base["candidate_pools"] = list(incoming.get("candidate_pools", []))
        return base
    base["selected_candidates"] = list(
        _items_by_row_key(base.get("selected_candidates", []), incoming.get("selected_candidates", [])).values()
    )
    base["candidate_pools"] = list(
        _items_by_row_key(base.get("candidate_pools", []), incoming.get("candidate_pools", [])).values()
    )
    if incoming.get("codex_session_id"):
        base["codex_session_id"] = incoming.get("codex_session_id")
    base["updated_at"] = incoming.get("updated_at") or base.get("updated_at")
    return base



def _lookup_row_item(items_by_key: dict[str, dict[str, Any]], row: SearchInputRow) -> dict[str, Any] | None:
    for key in (
        row_recovery_key(row),
        _path_row_recovery_key(row),
        legacy_row_recovery_key(row),
        _metadata_row_key(row),
        _beat_asset_row_key(row),
        _beat_only_row_key(row),
    ):
        item = items_by_key.get(key)
        if item:
            return item
    return None


def _rows_by_any_recovery_key(rows: list[SearchInputRow]) -> dict[str, SearchInputRow]:
    result: dict[str, SearchInputRow] = {}
    for row in rows:
        result[row_recovery_key(row)] = row
        result[_path_row_recovery_key(row)] = row
        result[legacy_row_recovery_key(row)] = row
        result[_metadata_row_key(row)] = row
        result[_beat_asset_row_key(row)] = row
        result[_beat_only_row_key(row)] = row
    return result


def _beat_only_row_key(row: SearchInputRow) -> str:
    raw = json.dumps({"beat_id": row.beat_id}, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _beat_asset_row_key(row: SearchInputRow) -> str:
    payload = {
        "asset_id": row.asset_id or row.beat_id,
        "beat_id": row.beat_id,
    }
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _metadata_row_key(row: SearchInputRow) -> str:
    payload = {
        "row_number": row.row_number,
        "asset_id": row.asset_id or row.beat_id,
        "beat_id": row.beat_id,
    }
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _normalise_existing_selected(items: Any, rows_by_key: dict[str, SearchInputRow]) -> dict[str, dict[str, Any]]:
    normalised: dict[str, dict[str, Any]] = {}
    for key, item in _items_by_row_key(items).items():
        row = rows_by_key.get(key)
        if not row:
            normalised[key] = item
            continue
        item = dict(item)
        item["row_key"] = row_recovery_key(row)
        item["row_number"] = row.row_number
        item["beat_id"] = row.beat_id
        item["asset_id"] = row.asset_id
        normalised[row_recovery_key(row)] = item
    return normalised


def _normalise_existing_pools(items: Any, rows_by_key: dict[str, SearchInputRow]) -> dict[str, dict[str, Any]]:
    normalised: dict[str, dict[str, Any]] = {}
    for key, item in _items_by_row_key(items).items():
        row = rows_by_key.get(key)
        if not row:
            normalised[key] = item
            continue
        item = dict(item)
        item["row_key"] = row_recovery_key(row)
        item["row_number"] = row.row_number
        item["beat_id"] = row.beat_id
        item["asset_id"] = row.asset_id
        normalised[row_recovery_key(row)] = item
    return normalised


def _items_by_row_key(*groups: Any) -> dict[str, dict[str, Any]]:
    items: dict[str, dict[str, Any]] = {}
    for group in groups:
        for item in group if isinstance(group, list) else []:
            if not isinstance(item, dict):
                continue
            keys = [
                str(item.get("row_key") or "").strip(),
                _legacy_item_row_key(item),
                _legacy_item_beat_asset_key(item),
                _legacy_item_beat_only_key(item),
            ]
            for key in keys:
                if key:
                    items[key] = item
    return items


def _legacy_item_row_key(item: dict[str, Any]) -> str:
    payload = {
        "row_number": item.get("row_number"),
        "asset_id": item.get("asset_id") or item.get("beat_id"),
        "beat_id": item.get("beat_id"),
    }
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _legacy_item_beat_asset_key(item: dict[str, Any]) -> str:
    payload = {
        "asset_id": item.get("asset_id") or item.get("beat_id"),
        "beat_id": item.get("beat_id"),
    }
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _legacy_item_beat_only_key(item: dict[str, Any]) -> str:
    raw = json.dumps({"beat_id": item.get("beat_id")}, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _candidate_to_recovery(candidate: StockCandidate) -> dict[str, Any]:
    data = asdict(candidate)
    data["raw_metadata"] = _json_safe(data.get("raw_metadata") or {})
    return data


def _candidate_from_recovery(data: dict[str, Any], row: SearchInputRow) -> StockCandidate | None:
    item_url = str(data.get("item_url") or "").strip()
    title = str(data.get("title") or "").strip()
    if not item_url or not title:
        return None
    return StockCandidate(
        candidate_id=str(data.get("candidate_id") or "").strip() or f"recovered_{row.row_number}",
        source_row_id=row.row_id,
        source_row_number=row.row_number,
        beat_id=row.beat_id,
        asset_id=str(data.get("asset_id") or row.asset_id or row.beat_id).strip(),
        main_idea=row.main_idea,
        avoid=row.avoid,
        visual_query=str(data.get("visual_query") or row.visual_query).strip(),
        search_query=str(data.get("search_query") or row.visual_query).strip(),
        title=title,
        item_url=item_url,
        item_type=str(data.get("item_type") or row.item_type or "stock-video"),
        thumbnail_url=str(data.get("thumbnail_url") or "").strip(),
        preview_video_url=str(data.get("preview_video_url") or "").strip(),
        duration=str(data.get("duration") or "").strip(),
        raw_metadata=_json_safe(data.get("raw_metadata") or {}),
        status=str(data.get("status") or "new"),
        download_status=str(data.get("download_status") or "download_pending"),
        download_filename=str(data.get("download_filename") or ""),
        download_error=str(data.get("download_error") or ""),
        provider=str(data.get("provider") or ""),
        path=str(data.get("path") or ""),
        file_size_mb=_float_or_zero(data.get("file_size_mb")),
        selected_format=str(data.get("selected_format") or "").strip(),
        created_at=str(data.get("created_at") or datetime.now().isoformat(timespec="seconds")),
    )


def _float_or_zero(value: Any) -> float:
    try:
        return max(0.0, float(value or 0))
    except (TypeError, ValueError):
        return 0.0


def _json_safe(value: Any) -> Any:
    try:
        json.dumps(value, ensure_ascii=False)
        return value
    except TypeError:
        return json.loads(json.dumps(value, ensure_ascii=False, default=str))