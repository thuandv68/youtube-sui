"""Controller dùng chung cho các browser nhúng."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

from PySide6.QtCore import QObject, QUrl, Signal
from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile
from PySide6.QtWebEngineWidgets import QWebEngineView

from app.constants import DEFAULT_BROWSER_ZOOM
from app.settings_service import AppSettings


class BrowserController(QObject):
    """Bọc QWebEngineView và quản lý profile, zoom cùng proxy authentication."""

    load_finished = Signal(bool)
    url_changed = Signal(str)

    def __init__(self, view: QWebEngineView, profile_dir: Path, profile_name: str = "FootageFinderProfile") -> None:
        super().__init__(view)
        self.view = view
        self.profile_dir = profile_dir
        self.zoom_factor = DEFAULT_BROWSER_ZOOM
        self.proxy_username = ""
        self.proxy_password = ""
        self.profile = QWebEngineProfile(profile_name, view)
        self.profile.setPersistentStoragePath(str(profile_dir))
        self.profile.setCachePath(str(profile_dir / "cache"))
        self.profile.setPersistentCookiesPolicy(QWebEngineProfile.ForcePersistentCookies)

        self.page = QWebEnginePage(self.profile, view)
        self.view.setPage(self.page)
        self.view.setZoomFactor(self.zoom_factor)
        self.page.proxyAuthenticationRequired.connect(self._on_proxy_authentication_required)
        self.view.loadFinished.connect(self._on_load_finished)
        self.view.urlChanged.connect(lambda url: self.url_changed.emit(url.toString()))

    def set_profile(self, profile: QWebEngineProfile) -> None:
        """Dùng profile khác (vd. đổi tài khoản Muse): thay trang hiển thị, trang cũ bị hủy."""
        if self.page.profile() is profile:
            return
        old = self.page
        self.profile = profile
        self.page = QWebEnginePage(profile, self.view)
        self.page.proxyAuthenticationRequired.connect(self._on_proxy_authentication_required)
        self.view.setPage(self.page)
        self.view.setZoomFactor(self.zoom_factor)
        old.deleteLater()

    def load_url(self, url: str) -> None:
        self.view.setZoomFactor(self.zoom_factor)
        self.view.load(QUrl(url))

    def current_url(self) -> str:
        return self.view.url().toString()

    def run_javascript(self, script: str, callback: Callable[[Any], None]) -> None:
        self.page.runJavaScript(script, callback)

    def set_zoom_factor(self, factor: float) -> None:
        """Đặt zoom cho browser nhúng."""
        self.zoom_factor = factor
        self.view.setZoomFactor(factor)

    def apply_settings(self, settings: AppSettings) -> None:
        """Áp các setting browser có thể đổi trong phiên hiện tại."""
        self.proxy_username = settings.proxy_username
        self.proxy_password = settings.proxy_password
        self.set_zoom_factor(settings.browser_zoom)

    def get_zoom_factor(self) -> float:
        """Trả về zoom factor hiện tại của browser."""
        return self.zoom_factor

    def _on_load_finished(self, ok: bool) -> None:
        # QWebEngineView giữ zoom qua navigation. Gọi setZoomFactor đồng bộ ngay
        # trong loadFinished có thể làm QtWebEngine segfault trên macOS khi renderer
        # vừa hoàn tất commit frame đầu tiên.
        self.load_finished.emit(ok)

    def _on_proxy_authentication_required(self, request_url, authenticator, proxy_host: str) -> None:
        """Cung cấp auth cho proxy nếu Qt WebEngine yêu cầu."""
        del request_url, proxy_host
        if not self.proxy_username:
            return
        authenticator.setUser(self.proxy_username)
        authenticator.setPassword(self.proxy_password)
