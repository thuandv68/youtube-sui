"""Xóa một tài khoản Muse phải xóa cookie đăng nhập ngay, không đợi lần mở app sau."""

import os
import sqlite3
import time

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEventLoop, QTimer, QUrl
from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile
from PySide6.QtWidgets import QApplication

from features.generation.application.muse_accounts import MuseAccountManager
from infrastructure.browser.cookie_import import CookieSpec
from providers.muse.account_store import MuseAccountStore


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


class FakeView:
    """Thay BrowserController/MuseClient: chỉ giữ trang và profile, không tải mạng."""

    HOME_URL = "about:blank"

    def __init__(self) -> None:
        self.profile = QWebEngineProfile()
        self.page = QWebEnginePage(self.profile)

    def set_profile(self, profile) -> None:
        old = self.page
        self.page = QWebEnginePage(profile)
        # Profile chỉ nhận cookie khi đã có trang mở; setHtml không tải mạng.
        self.page.setHtml("<p>test</p>", QUrl("https://muse.ai/"))
        old.deleteLater()

    def load_url(self, url: str) -> None:
        pass


def _spin(done, seconds=45):
    """Chạy vòng sự kiện Qt tới khi `done()` đúng; Chromium ghi cookie xuống đĩa chậm nhất khoảng 30 giây."""
    end = time.time() + seconds
    while not done() and time.time() < end:
        loop = QEventLoop()
        QTimer.singleShot(200, loop.quit)
        loop.exec()
    return done()


def _on_disk(folder):
    """Tên cookie trong file Cookies của profile."""
    path = folder / "Cookies"
    if not path.exists():
        return set()
    try:
        db = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        try:
            return {row[0] for row in db.execute("select name from cookies")}
        finally:
            db.close()
    except sqlite3.OperationalError:
        return None


SPEC = [CookieSpec(name="hatch_sess", value="test", domain=".muse.ai", expires=time.time() + 86400)]


def _manager(tmp_path, **kwargs):
    return MuseAccountManager(kwargs.pop("store", None) or MuseAccountStore(tmp_path), FakeView(), FakeView(), **kwargs)


@pytest.mark.parametrize("page_open", [True, False])
def test_remove_deletes_only_that_accounts_cookies(app, tmp_path, page_open):
    main = _manager(tmp_path)
    lane2 = _manager(tmp_path, store=main.store, lane_name="Muse 2", lane_index=2, share_with=main)
    main.peers, lane2.peers = [lane2], [main]
    keep, gone = main.store.add("giữ"), main.store.add("xóa")
    keep_dir, gone_dir = tmp_path / keep.profile, tmp_path / gone.profile
    for account in (keep, gone):
        main.switch_to(account.id)
        lane2.switch_to(account.id)
        _spin(lambda: False, 1.5)
        main._write_cookies(account, SPEC)
        assert _spin(lambda: "hatch_sess" in (_on_disk(tmp_path / account.profile) or ()))
    if not page_open:
        # Tài khoản đã mở trong phiên nhưng giờ không trang nào dùng.
        main.switch_to(keep.id)
        lane2.switch_to(keep.id)
        _spin(lambda: False, 1)

    main.remove(gone.id)

    assert _spin(lambda: _on_disk(gone_dir) == set())
    assert "hatch_sess" in _on_disk(keep_dir)
    assert main.current_id == keep.id
    assert main.client.page.profile() is main.profile_for(keep)
    if page_open:
        assert lane2.client.page.profile() is lane2._blank_profile
        assert lane2.browser.page.profile() is lane2._blank_profile


def test_remove_unopened_account_deletes_its_folder(app, tmp_path):
    main = _manager(tmp_path)
    keep, gone = main.store.add("giữ"), main.store.add("xóa")
    for account in (keep, gone):
        (main.store.profile_dir(account) / "Cookies").write_text("x")

    main.remove(gone.id)

    assert not (tmp_path / gone.profile).exists()
    assert (tmp_path / keep.profile / "Cookies").exists()


def test_remove_all_deletes_unopened_folders(app, tmp_path):
    main = _manager(tmp_path)
    account = main.store.add("xóa")
    (main.store.profile_dir(account) / "Cookies").write_text("x")

    main.remove_all()

    assert not (tmp_path / account.profile).exists()
