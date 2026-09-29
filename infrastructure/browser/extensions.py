"""Cài và quản lý Chrome extension (Manifest V3) cho profile browser nhúng.

QtWebEngine (>= 6.10) tự nạp lại extension đã cài mỗi lần mở app nhưng luôn ở trạng thái TẮT,
nên danh sách extension người dùng đã bật được lưu riêng trong `extensions_state.json` của profile
và bật lại ngay khi Qt báo nạp xong (trước khi page kịp chạy content script).

Nguồn cài: thư mục đã giải nén, file .zip, file .crx, hoặc link/ID Chrome Web Store (tải .crx
từ máy chủ update chính thức của Google).
"""

from __future__ import annotations

import json
import re
import shutil
import struct
import tempfile
import threading
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QObject, Signal
from PySide6.QtWebEngineCore import QWebEngineExtensionInfo, QWebEngineProfile

STATE_FILE_NAME = "extensions_state.json"
WEBSTORE_ID_RE = re.compile(r"(?<![a-p])([a-p]{32})(?![a-p])")
WEBSTORE_CRX_URL = (
    "https://clients2.google.com/service/update2/crx?response=redirect&prodversion={version}"
    "&acceptformat=crx2,crx3&x=id%3D{extension_id}%26uc"
)
DOWNLOAD_TIMEOUT_SECONDS = 60


@dataclass(frozen=True)
class ExtensionEntry:
    """Thông tin một extension người dùng cài, dùng để hiển thị trên UI."""

    id: str
    name: str
    description: str
    enabled: bool
    popup_url: str
    error: str


class ExtensionService(QObject):
    """Bọc QWebEngineExtensionManager của một profile, nhớ trạng thái bật/tắt giữa các phiên."""

    changed = Signal()
    message = Signal(str, str)  # level, text
    _webstore_downloaded = Signal(str, str, str)  # crx path, extension id, lỗi

    def __init__(self, profile: QWebEngineProfile, state_dir: Path, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.profile = profile
        self.manager = profile.extensionManager()
        self.state_path = state_dir / STATE_FILE_NAME
        self._enabled_ids = self._load_enabled_ids()
        self._temp_dirs: list[Path] = []
        self.manager.loadFinished.connect(self._on_load_finished)
        self.manager.installFinished.connect(self._on_install_finished)
        self.manager.uninstallFinished.connect(self._on_uninstall_finished)
        self._webstore_downloaded.connect(self._on_webstore_downloaded)

    def extensions(self) -> list[ExtensionEntry]:
        """Extension người dùng đã cài (bỏ qua extension có sẵn của Qt như PDF viewer)."""
        entries = [
            ExtensionEntry(
                id=info.id(),
                name=info.name() or info.id(),
                description=info.description(),
                enabled=info.isEnabled(),
                popup_url=info.actionPopupUrl().toString(),
                error=info.error(),
            )
            for info in self.manager.extensions()
            if info.isInstalled()
        ]
        return sorted(entries, key=lambda entry: entry.name.lower())

    def install_from_path(self, source: str | Path) -> None:
        """Cài từ thư mục giải nén, file .zip hoặc file .crx."""
        path = Path(source)
        if not path.exists():
            self.message.emit("ERROR", f"Không tìm thấy extension: {path}")
            return
        if path.is_dir() and not (path / "manifest.json").is_file():
            self.message.emit("ERROR", "Thư mục extension phải có manifest.json ở cấp ngoài cùng.")
            return
        if path.is_file() and path.suffix.lower() == ".crx":
            try:
                path = self._crx_to_zip(path)
            except ValueError as exc:
                self.message.emit("ERROR", f"File .crx không hợp lệ: {exc}")
                return
        self.message.emit("INFO", f"Đang cài extension từ {path.name}…")
        self.manager.installExtension(str(path))

    def install_from_webstore(self, url_or_id: str) -> bool:
        """Tải .crx từ Chrome Web Store theo link hoặc ID rồi cài. Trả về False nếu input sai."""
        match = WEBSTORE_ID_RE.search(url_or_id.strip().lower())
        if not match:
            self.message.emit("ERROR", "Không nhận ra ID extension. Dán link dạng chromewebstore.google.com/detail/…/<ID>.")
            return False
        extension_id = match.group(1)
        version = self._chromium_version()
        self.message.emit("INFO", f"Đang tải extension {extension_id} từ Chrome Web Store…")
        threading.Thread(
            target=self._download_webstore_crx,
            args=(extension_id, version),
            name=f"crx-download-{extension_id}",
            daemon=True,
        ).start()
        return True

    def set_enabled(self, extension_id: str, enabled: bool) -> None:
        info = self._info(extension_id)
        if info is None:
            return
        self.manager.setExtensionEnabled(info, enabled)
        if enabled:
            self._enabled_ids.add(extension_id)
        else:
            self._enabled_ids.discard(extension_id)
        self._save_enabled_ids()
        self.changed.emit()

    def uninstall(self, extension_id: str) -> None:
        info = self._info(extension_id)
        if info is None:
            return
        self._enabled_ids.discard(extension_id)
        self._save_enabled_ids()
        self.manager.uninstallExtension(info)

    def _info(self, extension_id: str) -> QWebEngineExtensionInfo | None:
        for info in self.manager.extensions():
            if info.id() == extension_id:
                return info
        return None

    def _on_load_finished(self, info: QWebEngineExtensionInfo) -> None:
        # Qt nạp lại extension đã cài khi mở app ở trạng thái tắt: bật lại những cái người dùng đã bật.
        if info.isInstalled() and not info.error() and info.id() in self._enabled_ids and not info.isEnabled():
            self.manager.setExtensionEnabled(info, True)
        self.changed.emit()

    def _on_install_finished(self, info: QWebEngineExtensionInfo) -> None:
        self._cleanup_temp_dirs()
        if info.error():
            self.message.emit("ERROR", f"Cài extension thất bại: {info.error()} (chỉ hỗ trợ Manifest V3).")
            self.changed.emit()
            return
        self.manager.setExtensionEnabled(info, True)
        self._enabled_ids.add(info.id())
        self._save_enabled_ids()
        self.message.emit("SUCCESS", f"Đã cài và bật extension: {info.name()}.")
        self.changed.emit()

    def _on_uninstall_finished(self, info: QWebEngineExtensionInfo) -> None:
        if info.error():
            self.message.emit("ERROR", f"Gỡ extension thất bại: {info.error()}")
        else:
            self.message.emit("SUCCESS", f"Đã gỡ extension: {info.name()}.")
        self.changed.emit()

    def _download_webstore_crx(self, extension_id: str, version: str) -> None:
        """Chạy trên thread phụ; kết quả gửi về thread UI qua signal."""
        url = WEBSTORE_CRX_URL.format(version=version, extension_id=extension_id)
        user_agent = self.profile.httpUserAgent()
        try:
            request = urllib.request.Request(url, headers={"User-Agent": user_agent})
            with urllib.request.urlopen(request, timeout=DOWNLOAD_TIMEOUT_SECONDS) as response:
                data = response.read()
            if not data:
                raise ValueError("Chrome Web Store không trả về file (extension không tồn tại hoặc bị giới hạn vùng).")
            temp_dir = Path(tempfile.mkdtemp(prefix="yts_crx_"))
            crx_path = temp_dir / f"{extension_id}.crx"
            crx_path.write_bytes(data)
            self._webstore_downloaded.emit(str(crx_path), extension_id, "")
        except Exception as exc:  # noqa: BLE001 - báo mọi lỗi mạng/HTTP lên UI
            self._webstore_downloaded.emit("", extension_id, str(exc))

    def _on_webstore_downloaded(self, crx_path: str, extension_id: str, error: str) -> None:
        if error:
            self.message.emit("ERROR", f"Tải extension {extension_id} thất bại: {error}")
            return
        self._temp_dirs.append(Path(crx_path).parent)
        self.install_from_path(crx_path)

    def _crx_to_zip(self, crx_path: Path) -> Path:
        """Bỏ header CRX2/CRX3 để lấy phần zip bên trong (Qt chỉ nhận thư mục hoặc .zip)."""
        data = crx_path.read_bytes()
        if data[:4] != b"Cr24" or len(data) < 16:
            raise ValueError("thiếu magic 'Cr24'")
        version = struct.unpack("<I", data[4:8])[0]
        if version == 3:
            header_size = struct.unpack("<I", data[8:12])[0]
            zip_start = 12 + header_size
        elif version == 2:
            key_size, signature_size = struct.unpack("<II", data[8:16])
            zip_start = 16 + key_size + signature_size
        else:
            raise ValueError(f"phiên bản CRX {version} không hỗ trợ")
        temp_dir = Path(tempfile.mkdtemp(prefix="yts_crx_zip_"))
        self._temp_dirs.append(temp_dir)
        zip_path = temp_dir / f"{crx_path.stem}.zip"
        zip_path.write_bytes(data[zip_start:])
        if not zipfile.is_zipfile(zip_path):
            raise ValueError("phần nội dung không phải zip")
        return zip_path

    def _cleanup_temp_dirs(self) -> None:
        for temp_dir in self._temp_dirs:
            shutil.rmtree(temp_dir, ignore_errors=True)
        self._temp_dirs.clear()

    def _chromium_version(self) -> str:
        match = re.search(r"Chrome/([\d.]+)", self.profile.httpUserAgent())
        return match.group(1) if match else "130.0.0.0"

    def _load_enabled_ids(self) -> set[str]:
        try:
            data = json.loads(self.state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return set()
        return {str(item) for item in data.get("enabled", []) if isinstance(item, str)}

    def _save_enabled_ids(self) -> None:
        payload = {"enabled": sorted(self._enabled_ids)}
        try:
            self.state_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        except OSError as exc:
            self.message.emit("WARN", f"Không lưu được trạng thái extension: {exc}")

