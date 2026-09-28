"""Hộp chọn file CSV dùng chung, nhớ thư mục chọn lần cuối giữa các lần mở app."""

from __future__ import annotations

import json
import os
from pathlib import Path

from PySide6.QtWidgets import QFileDialog, QWidget

from app.paths import user_data_dir


def _state_path() -> Path:
    return user_data_dir() / "ui_state.json"


def _load_state() -> dict:
    try:
        data = json.loads(_state_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def last_csv_dir() -> str:
    """Thư mục chứa CSV chọn lần cuối; thư mục đã bị xóa thì lùi lên thư mục cha còn tồn tại."""
    folder = Path(str(_load_state().get("last_csv_dir") or ""))
    if not str(folder) or str(folder) == ".":
        return ""
    for candidate in (folder, *folder.parents):
        if candidate.is_dir():
            return str(candidate)
    return ""


def remember_csv_path(path: str | Path) -> None:
    state = _load_state()
    state["last_csv_dir"] = str(Path(path).resolve().parent)
    target = _state_path()
    tmp = target.with_name(target.name + ".tmp")
    try:
        tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, target)
    except OSError:
        pass


def choose_csv_file(parent: QWidget, title: str = "Chọn file CSV") -> str:
    """Mở hộp chọn CSV tại thư mục lần trước; trả "" nếu người dùng hủy."""
    path, _ = QFileDialog.getOpenFileName(parent, title, last_csv_dir(), "CSV Files (*.csv)")
    if path:
        remember_csv_path(path)
    return path
