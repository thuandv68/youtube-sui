"""Service áp cấu hình proxy cho app."""

from __future__ import annotations

import atexit

from PySide6.QtNetwork import QNetworkProxy

from app.settings_service import AppSettings
from infrastructure.proxy.local_socks_bridge import LocalSocksBridge, UpstreamSocks5


_bridge: LocalSocksBridge | None = None


def stop_app_proxy() -> None:
    """Dừng local proxy bridge nếu đang chạy."""
    global _bridge
    if _bridge is not None:
        _bridge.stop()
        _bridge = None


atexit.register(stop_app_proxy)


def proxy_signature(settings: AppSettings) -> tuple[bool, str, int, str, str]:
    """Tạo signature ngắn để biết cấu hình proxy có thay đổi không."""
    return (
        bool(settings.proxy_socks5_enabled),
        settings.proxy_host,
        int(settings.proxy_port),
        settings.proxy_username,
        settings.proxy_password,
    )


def proxy_summary(settings: AppSettings) -> str:
    """Mô tả proxy ngắn gọn, không log password."""
    if not settings.proxy_socks5_enabled:
        return "direct"
    auth = " có auth" if settings.proxy_username else ""
    return f"SOCKS5 {settings.proxy_host}:{settings.proxy_port}{auth}"


def active_local_http_proxy_url() -> str:
    """Trả về HTTP proxy local đang dùng cho browser, nếu có."""
    if _bridge is None:
        return ""
    return f"http://127.0.0.1:{_bridge.port}"


def apply_app_proxy(settings: AppSettings) -> str:
    """Áp proxy ở cấp application cho Qt/Qt WebEngine."""
    global _bridge
    stop_app_proxy()

    if not settings.proxy_socks5_enabled:
        QNetworkProxy.setApplicationProxy(QNetworkProxy(QNetworkProxy.ProxyType.NoProxy))
        return proxy_summary(settings)

    _bridge = LocalSocksBridge(
        UpstreamSocks5(
            host=settings.proxy_host,
            port=settings.proxy_port,
            username=settings.proxy_username,
            password=settings.proxy_password,
        )
    )
    _bridge.start()

    proxy = QNetworkProxy()
    proxy.setType(QNetworkProxy.ProxyType.HttpProxy)
    proxy.setHostName("127.0.0.1")
    proxy.setPort(_bridge.port)
    QNetworkProxy.setApplicationProxy(proxy)
    return f"{proxy_summary(settings)} qua local bridge 127.0.0.1:{_bridge.port}"
