"""Giữ browser nhúng khai báo nhất quán với Chromium đang chạy.

QtWebEngine mặc định gửi User-Agent có "QtWebEngine/x.y", Client Hints chỉ có thương hiệu
"Chromium", 0 plugin và ngôn ngữ "en".

Module này không tạo fingerprint ngẫu nhiên hay giả phần cứng. Mục tiêu là không để
header, Client Hints và cấu hình network tự mâu thuẫn, đồng thời hạn chế WebRTC/DNS
đi tắt khỏi proxy.
"""

from __future__ import annotations

import os
import re

from PySide6.QtWebEngineCore import QWebEngineProfile, QWebEngineSettings

ACCEPT_LANGUAGE = "vi-VN,vi;q=0.9,en-US;q=0.8,en;q=0.7"
GREASE_BRAND = ("Not=A?Brand", "24.0.0.0")
CHROMIUM_FLAGS_ENV = "QTWEBENGINE_CHROMIUM_FLAGS"
WEBRTC_PROXY_FLAG = "--force-webrtc-ip-handling-policy=disable_non_proxied_udp"


def configure_chromium_proxy_privacy(proxy_enabled: bool) -> None:
    """Chặn WebRTC UDP đi thẳng khi phiên browser được cấu hình qua proxy.

    QtWebEngine đọc biến này khi Chromium khởi tạo, nên hàm phải được gọi
    trước QApplication/QWebEngineProfile. Nếu người dùng đã chọn policy WebRTC
    riêng thì tôn trọng giá trị đó.
    """
    if not proxy_enabled:
        return
    current = os.environ.get(CHROMIUM_FLAGS_ENV, "").strip()
    if "--force-webrtc-ip-handling-policy=" in current:
        return
    os.environ[CHROMIUM_FLAGS_ENV] = f"{current} {WEBRTC_PROXY_FLAG}".strip()


def apply_chrome_identity(profile: QWebEngineProfile) -> None:
    """Bỏ token Qt và áp một identity nhất quán cho tất cả profile."""
    user_agent = re.sub(r"\s*QtWebEngine/\S+", "", profile.httpUserAgent()).strip()
    profile.setHttpUserAgent(user_agent)
    profile.setHttpAcceptLanguage(ACCEPT_LANGUAGE)

    hints = profile.clientHints()
    versions = {str(key): str(value) for key, value in dict(hints.fullVersionList() or {}).items()}
    chromium = versions.get("Chromium") or _version_from_user_agent(user_agent)
    if chromium:
        # Giữ GREASE brand/version do chính Chromium sinh ra; hard-code một brand khác
        # phiên bản làm Client Hints trông mâu thuẫn với engine thật.
        full_versions = dict(versions)
        if not any(brand not in {"Chromium", "Google Chrome"} for brand in full_versions):
            full_versions[GREASE_BRAND[0]] = GREASE_BRAND[1]
        full_versions["Chromium"] = chromium
        full_versions["Google Chrome"] = chromium
        hints.setFullVersionList(full_versions)
        hints.setFullVersion(chromium)

    settings = profile.settings()
    settings.setAttribute(QWebEngineSettings.WebAttribute.PluginsEnabled, True)
    settings.setAttribute(QWebEngineSettings.WebAttribute.PdfViewerEnabled, True)
    # Tránh DNS prefetch và ICE candidate WebRTC làm lộ interface/IP không cùng
    # đường với HTTP proxy. Flag Chromium phía trên chặn thêm non-proxied UDP.
    settings.setAttribute(QWebEngineSettings.WebAttribute.DnsPrefetchEnabled, False)
    settings.setAttribute(QWebEngineSettings.WebAttribute.WebRTCPublicInterfacesOnly, True)


def _version_from_user_agent(user_agent: str) -> str:
    match = re.search(r"Chrome/([\d.]+)", user_agent)
    return match.group(1) if match else ""
