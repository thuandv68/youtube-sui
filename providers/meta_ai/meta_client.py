"""Điều khiển chat meta.ai qua DOM: cùng cách làm với Muse (trang ẩn ngoài màn hình, profile riêng mỗi tài khoản).

Khác Muse: đoạn chat mới là trang chủ "/" (gửi tin đầu thì URL thành /prompt/<uuid>), ô nhập là Lexical
editor, và trước khi gửi luôn chọn chế độ "Suy nghĩ" (Meta viết prompt thành kịch bản chi tiết, video đẹp hơn).
Meta không có trang hạn mức: hết quota chỉ biết qua chữ trong câu trả lời (xem domain/meta_ai.py).

CHƯA TEST APP CHẠY THỰC TẾ VỚI META.AI (2026-10-15): selector/luồng lấy từ thử thủ công trên Chrome; chưa chạy
client này với tài khoản đã đăng nhập trong app (đặc biệt fill_js ghi Lexical editor state). Xem
features/generation/README.md.
"""

from __future__ import annotations

from typing import Any, Callable

from PySide6.QtCore import QTimer

from providers.meta_ai import dom_scripts
from providers.muse.muse_client import MuseClient

META_HOME_URL = "https://www.meta.ai/"
MODE_STEP_MS = 500
MODE_ATTEMPTS = 4


class MetaClient(MuseClient):
    NAME = "Meta AI"
    HOST = "meta.ai"
    HOME_URL = META_HOME_URL
    NEW_CHAT_URL = META_HOME_URL
    NEW_CHAT_PATH = "/"
    CHAT_PATH_MARK = "/prompt/"
    scripts = dom_scripts

    def _on_expected_page(self, data: dict[str, Any]) -> bool:
        # "/" có trong mọi URL: so đúng đường dẫn để không nhận nhầm trang đoạn chat cũ đang tải dở.
        return not self._expect_path or str(data.get("path") or "") == self._expect_path

    def read_usage(self, callback) -> None:  # noqa: ANN001 - Meta không có trang hạn mức
        callback(None, "Meta AI không có trang hạn mức")

    def send_message(self, message: str, key: str, callback: Callable[[bool, str], None]) -> None:
        """Chọn chế độ Suy nghĩ rồi gửi như Muse; không chọn được chế độ thì vẫn gửi (ghi log)."""

        def step(attempt: int) -> None:
            def on_mode(result: dict[str, Any] | None, error: str) -> None:
                code = str((result or {}).get("code") or "")
                if code == "selected":
                    QTimer.singleShot(MODE_STEP_MS, lambda: MuseClient.send_message(self, message, key, callback))
                    return
                if code == "opening" and attempt < MODE_ATTEMPTS:
                    QTimer.singleShot(MODE_STEP_MS, lambda: step(attempt + 1))
                    return
                self.diag.emit(f"không chọn được chế độ Suy nghĩ ({error or code}), gửi với chế độ hiện tại")
                MuseClient.send_message(self, message, key, callback)

            self.run(self.scripts.MODE_JS, on_mode)

        step(1)
