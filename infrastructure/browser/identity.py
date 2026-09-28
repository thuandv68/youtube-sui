"""Cho browser nhúng khai báo giống Chrome thật với website.

QtWebEngine mặc định gửi User-Agent có "QtWebEngine/x.y", Client Hints chỉ có thương hiệu
"Chromium", 0 plugin và ngôn ngữ "en". reCAPTCHA của Google Flow chấm các dấu hiệu này là bất
thường ("Chúng tôi nhận thấy có hoạt động bất thường…"), trong khi Chrome/Cốc Cốc cùng tài khoản
vẫn tạo video được (kiểm chứng 2026-09-28).
"""

from __future__ import annotations

import re

from PySide6.QtWebEngineCore import QWebEngineProfile, QWebEngineSettings

ACCEPT_LANGUAGE = "vi-VN,vi;q=0.9,en-US;q=0.8,en;q=0.7"
GREASE_BRAND = ("Not=A?Brand", "24.0.0.0")


def apply_chrome_identity(profile: QWebEngineProfile) -> None:
    """Bỏ dấu vết QtWebEngine, khai báo thương hiệu Google Chrome cùng phiên bản Chromium đang chạy."""
    user_agent = re.sub(r"\s*QtWebEngine/\S+", "", profile.httpUserAgent())
    profile.setHttpUserAgent(user_agent)
    profile.setHttpAcceptLanguage(ACCEPT_LANGUAGE)

    hints = profile.clientHints()
    versions = {str(key): str(value) for key, value in dict(hints.fullVersionList() or {}).items()}
    chromium = versions.get("Chromium") or _version_from_user_agent(user_agent)
    if chromium:
        hints.setFullVersionList({GREASE_BRAND[0]: GREASE_BRAND[1], "Chromium": chromium, "Google Chrome": chromium})
        hints.setFullVersion(chromium)

    settings = profile.settings()
    settings.setAttribute(QWebEngineSettings.WebAttribute.PluginsEnabled, True)
    settings.setAttribute(QWebEngineSettings.WebAttribute.PdfViewerEnabled, True)


def _version_from_user_agent(user_agent: str) -> str:
    match = re.search(r"Chrome/([\d.]+)", user_agent)
    return match.group(1) if match else ""
