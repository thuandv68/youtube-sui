"""Lưu cấu hình trang VEO3, job đang tạo dở, hàng đợi chờ gửi và khóa chạy của từng CSV."""

from __future__ import annotations

import hashlib
import json
import os
import time
from dataclasses import asdict
from pathlib import Path

from app.atomic_io import write_text_atomic
from app.paths import recovery_dir, user_data_dir
from features.generation.domain.models import GenerationFeatures, VideoSettings
from features.generation.domain.muse import MUSE_BATCH_DEFAULT, MUSE_BATCH_MAX, MUSE_BATCH_MIN

QUEUE_FILE_VERSION = 1
# Khóa không được làm mới quá lâu → coi như phiên giữ khóa đã chết (crash, tắt máy).
LOCK_STALE_SEC = 90


def settings_path() -> Path:
    return user_data_dir() / "generation_settings.json"


def _read_settings_file() -> dict:
    try:
        data = json.loads(settings_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def load_generation_settings() -> VideoSettings:
    data = _read_settings_file()
    video = data.get("video") if isinstance(data.get("video"), dict) else {}
    return VideoSettings(
        **{key: video[key] for key in VideoSettings.__dataclass_fields__ if key in video}
    ).normalized()


def save_generation_settings(settings: VideoSettings) -> None:
    payload = _read_settings_file()
    payload["video"] = asdict(settings.normalized())
    _write_json_atomic(settings_path(), payload)


def load_generation_features() -> GenerationFeatures:
    return GenerationFeatures.from_dict(_read_settings_file().get("features"))


def save_generation_features(features: GenerationFeatures) -> None:
    payload = _read_settings_file()
    payload["features"] = asdict(features)
    _write_json_atomic(settings_path(), payload)


def load_muse_batch_size() -> int:
    """Số prompt mỗi tin Muse người dùng chọn lần trước (khóa `muse` trong generation_settings.json)."""
    muse = _read_settings_file().get("muse")
    try:
        size = int(muse.get("batch_size")) if isinstance(muse, dict) else MUSE_BATCH_DEFAULT
    except (TypeError, ValueError):
        size = MUSE_BATCH_DEFAULT
    return max(MUSE_BATCH_MIN, min(MUSE_BATCH_MAX, size))


def save_muse_batch_size(size: int) -> None:
    payload = _read_settings_file()
    muse = payload.get("muse") if isinstance(payload.get("muse"), dict) else {}
    muse["batch_size"] = max(MUSE_BATCH_MIN, min(MUSE_BATCH_MAX, int(size)))
    payload["muse"] = muse
    _write_json_atomic(settings_path(), payload)


def load_chat_video_mode(default: str) -> str:
    """Bên tạo video ở trang Muse/Meta lần trước (khóa `chat_video.mode`): both | muse | muse2 | muse3 | meta."""
    section = _read_settings_file().get("chat_video")
    mode = section.get("mode") if isinstance(section, dict) else None
    return mode if mode in ("both", "muse", "muse2", "muse3", "meta") else default


def save_chat_video_mode(mode: str) -> None:
    payload = _read_settings_file()
    section = payload.get("chat_video") if isinstance(payload.get("chat_video"), dict) else {}
    section["mode"] = mode
    payload["chat_video"] = section
    _write_json_atomic(settings_path(), payload)


def _csv_key(csv_path: str | Path) -> str:
    return hashlib.sha1(str(Path(csv_path).resolve()).lower().encode("utf-8")).hexdigest()[:16]


# ---------- job đã gửi đi nhưng chưa nhận video ----------

def inflight_path(csv_path: str | Path) -> Path:
    return recovery_dir() / f"veo3_inflight_{_csv_key(csv_path)}.json"


def load_inflight(csv_path: str | Path) -> dict[str, dict]:
    """asset_id -> thông tin job đã gửi cho backend nhưng app chưa nhận được video."""
    try:
        data = json.loads(inflight_path(csv_path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    jobs = data.get("jobs") if isinstance(data, dict) else None
    return jobs if isinstance(jobs, dict) else {}


def save_inflight(csv_path: str | Path, jobs: dict[str, dict]) -> None:
    path = inflight_path(csv_path)
    if not jobs:
        _unlink(path)
        return
    _write_json_atomic(path, {"csv_path": str(Path(csv_path).resolve()), "jobs": jobs})


# ---------- batch Muse/Meta đã gửi, chưa tải về (lấy lại từ đoạn chat sau khi app crash) ----------

# Bản ghi cũ hơn mức này bỏ qua (đoạn chat có thể đã bị xoá / video hết hạn).
CHAT_INFLIGHT_MAX_AGE_SEC = 3 * 86400


def chat_inflight_path(csv_path: str | Path) -> Path:
    return recovery_dir() / f"chat_inflight_{_csv_key(csv_path)}.json"


def load_chat_inflight(csv_path: str | Path, now: float | None = None) -> dict[str, dict]:
    """Tên luồng (Muse 1, Muse 2, Meta AI...) -> {chat_url, key, batch_mode, ids, account_id, sent_at}."""
    try:
        data = json.loads(chat_inflight_path(csv_path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    lanes = data.get("lanes") if isinstance(data, dict) else None
    if not isinstance(lanes, dict):
        return {}
    now = time.time() if now is None else now
    return {
        lane: rec for lane, rec in lanes.items()
        if isinstance(rec, dict) and now - float(rec.get("sent_at") or 0) <= CHAT_INFLIGHT_MAX_AGE_SEC
    }


def save_chat_inflight(csv_path: str | Path, lane: str, record: dict | None) -> None:
    """Ghi (record) hoặc xoá (None) batch đang chờ của một luồng; các luồng khác giữ nguyên."""
    lanes = load_chat_inflight(csv_path)
    if record:
        lanes[lane] = record
    else:
        lanes.pop(lane, None)
    path = chat_inflight_path(csv_path)
    if not lanes:
        _unlink(path)
        return
    _write_json_atomic(path, {"csv_path": str(Path(csv_path).resolve()), "lanes": lanes})


# ---------- hàng đợi chưa gửi (khôi phục sau khi app bị đóng/crash) ----------

def queue_path(csv_path: str | Path) -> Path:
    return recovery_dir() / f"veo3_queue_{_csv_key(csv_path)}.json"


def save_queue(
    csv_path: str | Path,
    asset_ids: list[str],
    settings: VideoSettings,
    *,
    cooling_down: bool = False,
    reason: str = "",
) -> None:
    """Ghi danh sách asset còn chờ gửi (theo thứ tự). Danh sách rỗng thì xóa file."""
    path = queue_path(csv_path)
    unique = list(dict.fromkeys(asset_ids))
    if not unique:
        _unlink(path)
        return
    _write_json_atomic(path, {
        "version": QUEUE_FILE_VERSION,
        "csv_path": str(Path(csv_path).resolve()),
        "saved_at": time.time(),
        "asset_ids": unique,
        "settings": asdict(settings.normalized()),
        "cooling_down": bool(cooling_down),
        "reason": reason,
    })


def load_queue(csv_path: str | Path) -> dict | None:
    """Hàng đợi đã lưu; None nếu không có hoặc file hỏng/không khớp CSV."""
    try:
        data = json.loads(queue_path(csv_path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or data.get("version") != QUEUE_FILE_VERSION:
        return None
    ids = data.get("asset_ids")
    if not isinstance(ids, list) or not all(isinstance(item, str) for item in ids):
        return None
    if str(data.get("csv_path") or "").lower() != str(Path(csv_path).resolve()).lower():
        return None
    video = data.get("settings") if isinstance(data.get("settings"), dict) else {}
    data["settings"] = VideoSettings(
        **{key: video[key] for key in VideoSettings.__dataclass_fields__ if key in video}
    ).normalized()
    data["asset_ids"] = list(dict.fromkeys(ids))
    # File cũ (trước 2026-09-28) ghi "awaiting_verification" cho cùng trạng thái tạm dừng.
    data["cooling_down"] = bool(data.get("cooling_down") or data.pop("awaiting_verification", False))
    return data


def clear_queue(csv_path: str | Path) -> None:
    _unlink(queue_path(csv_path))


# ---------- khóa chạy: hai cửa sổ app không cùng gửi một CSV ----------

def lock_path(csv_path: str | Path) -> Path:
    return recovery_dir() / f"veo3_lock_{_csv_key(csv_path)}.json"


def acquire_run_lock(csv_path: str | Path, owner: str, now: float | None = None) -> tuple[bool, dict]:
    """Giữ khóa CSV cho `owner`. Trả (False, thông tin khóa) nếu phiên khác đang giữ và còn sống."""
    now = time.time() if now is None else now
    current = _read_lock(csv_path)
    if (
        current
        and current.get("owner") != owner
        and now - float(current.get("heartbeat") or 0) < LOCK_STALE_SEC
        and _pid_alive(current.get("pid"))
    ):
        return False, current
    info = {"owner": owner, "pid": os.getpid(), "acquired_at": now, "heartbeat": now}
    _write_json_atomic(lock_path(csv_path), info)
    return True, info


def refresh_run_lock(csv_path: str | Path, owner: str, now: float | None = None) -> bool:
    current = _read_lock(csv_path)
    if current and current.get("owner") != owner:
        return False
    info = dict(current or {"owner": owner, "pid": os.getpid(), "acquired_at": time.time()})
    info["heartbeat"] = time.time() if now is None else now
    _write_json_atomic(lock_path(csv_path), info)
    return True


def release_run_lock(csv_path: str | Path, owner: str) -> None:
    current = _read_lock(csv_path)
    if current and current.get("owner") == owner:
        _unlink(lock_path(csv_path))


def _pid_alive(pid: object) -> bool:
    """Process giữ khóa còn chạy không; không xác định được thì coi như còn (giữ nguyên hành vi cũ).

    App crash/bị tắt không kịp gỡ khóa: không cần chờ hết LOCK_STALE_SEC mới mở lại được CSV.
    """
    try:
        pid = int(pid)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return True
    if pid <= 0:
        return True
    if pid == os.getpid():
        return True
    if os.name == "nt":
        import ctypes

        process_query_limited_information = 0x1000
        still_active = 259
        error_invalid_parameter = 87
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        handle = kernel32.OpenProcess(process_query_limited_information, False, pid)
        if not handle:
            # Không mở được: process không tồn tại (ERROR_INVALID_PARAMETER) hay chỉ bị từ chối quyền.
            return ctypes.get_last_error() != error_invalid_parameter
        try:
            code = ctypes.c_ulong()
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return True
            return code.value == still_active
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except OSError:
        return True
    return True


def _read_lock(csv_path: str | Path) -> dict | None:
    try:
        data = json.loads(lock_path(csv_path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _unlink(path: Path) -> None:
    try:
        path.unlink()
    except FileNotFoundError:
        pass


def _write_json_atomic(path: Path, payload: dict) -> None:
    write_text_atomic(path, json.dumps(payload, ensure_ascii=False, indent=2))
