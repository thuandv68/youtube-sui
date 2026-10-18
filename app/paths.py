"""Path helper cho dữ liệu local của app."""

from __future__ import annotations

import sys
from pathlib import Path

def app_root() -> Path:
    """Trả về thư mục gốc của source app."""
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
    return Path(__file__).resolve().parents[1]

def portable_root() -> Path:
    """Thư mục chứa exe khi đóng gói, hoặc source root khi chạy dev."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return app_root()


def user_data_dir() -> Path:
    """Thư mục dữ liệu bền vững.

    Khi chạy source vẫn giữ data cạnh project để tương thích workflow hiện tại.
    Bản đóng gói macOS phải ghi vào Application Support vì `.app` có thể nằm trong
    thư mục chỉ đọc hoặc bị thay thế khi nâng cấp.
    """
    if getattr(sys, "frozen", False) and sys.platform == "darwin":
        path = Path.home() / "Library" / "Application Support" / "Footage Finder AI"
    else:
        path = portable_root() / "data"
    path.mkdir(parents=True, exist_ok=True)
    return path


def browser_profile_dir() -> Path:
    """Thư mục lưu cookie/session của browser Envato nhúng."""
    path = user_data_dir() / "browser_profile"
    path.mkdir(parents=True, exist_ok=True)
    return path


def google_flow_profile_dir() -> Path:
    """Thư mục lưu cookie/session của browser Google Flow nhúng."""
    path = user_data_dir() / "google_flow_profile"
    path.mkdir(parents=True, exist_ok=True)
    return path


def muse_profile_dir() -> Path:
    """Thư mục lưu cookie/session của browser Muse nhúng."""
    path = user_data_dir() / "muse_profile"
    path.mkdir(parents=True, exist_ok=True)
    return path


def meta_profile_dir() -> Path:
    """Thư mục cookie/session của browser Meta AI nhúng khi chưa thêm tài khoản nào (đăng nhập tay)."""
    path = user_data_dir() / "meta_profile"
    path.mkdir(parents=True, exist_ok=True)
    return path

def recovery_dir() -> Path:
    """Thư mục lưu recovery state của từng CSV project."""
    path = user_data_dir() / "recovery"
    path.mkdir(parents=True, exist_ok=True)
    return path


def ai_codex_tmp_dir() -> Path:
    """Thư mục file tạm (schema/output) khi gọi Codex CLI cho AI scoring."""
    path = user_data_dir() / "ai_codex_tmp"
    path.mkdir(parents=True, exist_ok=True)
    return path


def run_log_dir() -> Path:
    """Thư mục log tổng thể của từng lượt chạy (cùng chỗ với log download)."""
    path = user_data_dir() / "logs" / "run"
    path.mkdir(parents=True, exist_ok=True)
    return path


def download_log_dir() -> Path:
    """Thư mục log chi tiết từng lượt download."""
    path = user_data_dir() / "logs" / "download"
    path.mkdir(parents=True, exist_ok=True)
    return path



def assets_dir() -> Path:
    """Thư mục chứa asset tĩnh của app."""
    return app_root() / "assets"


def app_icon_path() -> Path:
    """Ảnh logo/icon chính của tool."""
    return assets_dir() / "icons" / "app_icon.png"


def login_icon_path() -> Path:
    """Icon nút Login (Codex CLI)."""
    return assets_dir() / "icons" / "login.svg"


def logout_icon_path() -> Path:
    """Icon nút Logout (Codex CLI)."""
    return assets_dir() / "icons" / "logout.svg"


def chevron_down_icon_path() -> Path:
    """Icon mũi tên xuống dùng cho combobox trong Settings."""
    return assets_dir() / "icons" / "chevron-down.svg"



def globe_icon_path() -> Path:
    """Icon nút Kiểm tra proxy."""
    return assets_dir() / "icons" / "globe.svg"


def download_icon_path() -> Path:
    """Icon nút Download trong Result."""
    return assets_dir() / "icons" / "download.svg"
