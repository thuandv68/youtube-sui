"""Client Python đóng vai "extension" trong kiểm thử tự động.

Nói cùng giao thức WS với extension Chrome thật, nhưng token là token GIẢ do issuer.py
phát (mô phỏng "người dùng bấm xác nhận trên trang thử nghiệm"). Dùng để chạy toàn bộ
kịch bản mà không cần mở trình duyệt.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import threading
import time
from typing import Callable

from issuer import issue_token
from ws_min import ws_connect


class FakeExtension:
    def __init__(
        self,
        host: str,
        port: int,
        *,
        pairing_key: bytes | None = None,
        token_factory: Callable[[str, str], str | None] | None = None,
        on_request: Callable[[dict], None] | None = None,
        auto_respond: bool = True,
    ) -> None:
        self.host = host
        self.port = port
        self.pairing_key = pairing_key
        # token_factory(request_id, action) -> token string, hoặc None để không trả token.
        self.token_factory = token_factory or (lambda rid, action: issue_token(rid, action))
        self.on_request = on_request
        self.auto_respond = auto_respond
        self.conn = None
        self._thread: threading.Thread | None = None
        self._running = False
        self.received: list[dict] = []

    def connect(self) -> None:
        self.conn = ws_connect(self.host, self.port)
        self.conn.send_text(json.dumps({"type": "hello", "client": "fake-extension", "version": "study-1"}))
        self._running = True
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def _loop(self) -> None:
        while self._running and self.conn:
            raw = self.conn.recv_text()
            if raw is None:
                break
            try:
                msg = json.loads(raw)
            except (ValueError, json.JSONDecodeError):
                continue
            self.received.append(msg)
            mtype = msg.get("type")
            if mtype == "challenge" and self.pairing_key is not None:
                proof = hmac.new(self.pairing_key, msg["challenge"].encode(), hashlib.sha256).hexdigest()
                self.conn.send_text(json.dumps({"type": "auth", "proof": proof}))
            elif mtype == "verify_request":
                if self.on_request:
                    self.on_request(msg)
                if self.auto_respond:
                    self._respond(msg)

    def _respond(self, msg: dict) -> None:
        rid = msg.get("id")
        action = msg.get("action", "")
        token = self.token_factory(rid, action)
        payload = {"type": "verify_response", "id": rid}
        if token is None:
            payload["error"] = "người dùng không xác nhận"
        else:
            payload["token"] = token
        # mô phỏng độ trễ nhỏ của thao tác người dùng
        time.sleep(0.02)
        if self.conn:
            self.conn.send_text(json.dumps(payload))

    def send_raw(self, text: str) -> None:
        if self.conn:
            self.conn.send_text(text)

    def close(self) -> None:
        self._running = False
        if self.conn:
            self.conn.close()
