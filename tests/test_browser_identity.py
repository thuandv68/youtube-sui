from __future__ import annotations

import os

from infrastructure.browser.identity import (
    ACCEPT_LANGUAGE,
    CHROMIUM_FLAGS_ENV,
    WEBRTC_PROXY_FLAG,
    apply_chrome_identity,
    configure_chromium_proxy_privacy,
)
from PySide6.QtWebEngineCore import QWebEngineSettings


class _Hints:
    def __init__(self) -> None:
        self.full_versions = {"Chromium": "134.0.6998.205"}
        self.full_version = ""

    def fullVersionList(self):
        return self.full_versions

    def setFullVersionList(self, value) -> None:
        self.full_versions = value

    def setFullVersion(self, value) -> None:
        self.full_version = value


class _Settings:
    def __init__(self) -> None:
        self.attributes = {}

    def setAttribute(self, attribute, enabled: bool) -> None:
        self.attributes[attribute] = enabled


class _Profile:
    def __init__(self) -> None:
        self.user_agent = (
            "Mozilla/5.0 AppleWebKit/537.36 "
            "Chrome/134.0.6998.205 Safari/537.36 QtWebEngine/6.10.1"
        )
        self.accept_language = ""
        self.hints = _Hints()
        self.web_settings = _Settings()

    def httpUserAgent(self) -> str:
        return self.user_agent

    def setHttpUserAgent(self, value: str) -> None:
        self.user_agent = value

    def setHttpAcceptLanguage(self, value: str) -> None:
        self.accept_language = value

    def clientHints(self):
        return self.hints

    def settings(self):
        return self.web_settings


def test_apply_chrome_identity_keeps_headers_and_network_policy_consistent():
    profile = _Profile()

    apply_chrome_identity(profile)

    assert "QtWebEngine/" not in profile.user_agent
    assert profile.accept_language == ACCEPT_LANGUAGE
    assert profile.hints.full_version == "134.0.6998.205"
    assert profile.hints.full_versions["Google Chrome"] == "134.0.6998.205"
    assert profile.web_settings.attributes[QWebEngineSettings.WebAttribute.DnsPrefetchEnabled] is False
    assert profile.web_settings.attributes[QWebEngineSettings.WebAttribute.WebRTCPublicInterfacesOnly] is True


def test_apply_chrome_identity_preserves_chromiums_grease_brand():
    profile = _Profile()
    profile.hints.full_versions["Not_A Brand"] = "8.0.0.0"

    apply_chrome_identity(profile)

    assert profile.hints.full_versions["Not_A Brand"] == "8.0.0.0"


def test_proxy_privacy_adds_webrtc_policy_once(monkeypatch):
    monkeypatch.setenv(CHROMIUM_FLAGS_ENV, "--disable-gpu")

    configure_chromium_proxy_privacy(True)
    configure_chromium_proxy_privacy(True)

    assert WEBRTC_PROXY_FLAG in os.environ[CHROMIUM_FLAGS_ENV]
    assert os.environ[CHROMIUM_FLAGS_ENV].count(WEBRTC_PROXY_FLAG) == 1


def test_proxy_privacy_does_not_change_direct_or_explicit_policy(monkeypatch):
    monkeypatch.setenv(CHROMIUM_FLAGS_ENV, "--disable-gpu")
    configure_chromium_proxy_privacy(False)
    assert os.environ[CHROMIUM_FLAGS_ENV] == "--disable-gpu"

    explicit = "--force-webrtc-ip-handling-policy=default_public_interface_only"
    monkeypatch.setenv(CHROMIUM_FLAGS_ENV, explicit)
    configure_chromium_proxy_privacy(True)
    assert os.environ[CHROMIUM_FLAGS_ENV] == explicit
