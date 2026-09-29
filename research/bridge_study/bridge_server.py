"""Ứng dụng nhận thông điệp (vai "app desktop") cho nghiên cứu localhost.

Mở WS server, chờ một "extension" nối vào, gửi verify_request và nhận verify_response.
Hai chế độ xác thực để so sánh:
  - open   : tin mọi client nối vào (giống extension thật đã phân tích).
  - paired : client phải chứng minh biết khóa ghép cặp (challenge–response HMAC);
             chỉ nhận các loại thông điệp trong allowlist.
Token do trang thử nghiệm phát là token GIẢ (issuer.py), không phải reCAPTCHA thật.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import threading
import time
import uuid
from dataclasses import dataclass, field

from issuer import ReplayStore, verify_token
from ws_min import WSConn, WSServer

CLIENT_ALLOWED_TYPES = {"hello", "auth", "verify_response", "keepalive", "pong"}


@dataclass
class VerifyResult:
    ok: bool
    reason: str
    token: str | None = None
    elapsed_ms: int = 0


@dataclass
class BridgeStats:
    rejected_messages: list[str] = field(default_factory=list)
    authed_clients: int = 0
    rejected_clients: int = 0
    events: list[str] = field(default_factory=list)


class BridgeServer:
    def __init__(self, mode: str = "open", pairing_key: bytes | None = None) -> None:
        assert mode in ("open", "paired")
        self.mode = mode
        self.pairing_key = pairing_key or b"pairing-key-demo"
        self.stats = BridgeStats()
        self._server: WSServer | None = None
        self._conn: WSConn | None = None
        self._conn_authed = False
        self._pending: dict[str, dict] = {}
        self._replay = ReplayStore()
        self._seen_request_ids: set[str] = set()
        self._lock = threading.Lock()

    # ---------- vòng đời ----------

    def start(self, host: str = "127.0.0.1", port: int = 0) -> int:
        self._server = WSServer(host, port, self._on_client)
        return self._server.start()

    def stop(self) -> None:
        if self._conn:
            self._conn.close()
        if self._server:
            self._server.stop()

    def _log(self, message: str) -> None:
        self.stats.events.append(f"{time.strftime('%H:%M:%S')} {message}")

    # ---------- phía server: xử lý client ----------

    def _on_client(self, conn: WSConn) -> None:
        self._conn = conn
        self._conn_authed = self.mode == "open"
        challenge = uuid.uuid4().hex
        if self.mode == "paired":
            conn.send_text(json.dumps({"type": "challenge", "challenge": challenge}))
        while True:
            raw = conn.recv_text()
            if raw is None:
                self._log("client ngắt kết nối")
                break
            try:
                msg = json.loads(raw)
            except (ValueError, json.JSONDecodeError):
                self.stats.rejected_messages.append("json hỏng")
                self._log("bỏ qua thông điệp JSON hỏng")
                continue
            mtype = msg.get("type")
            if self.mode == "paired" and mtype not in CLIENT_ALLOWED_TYPES:
                self.stats.rejected_messages.append(f"loại không cho phép: {mtype}")
                self._log(f"từ chối loại thông điệp: {mtype}")
                continue
            if mtype == "auth":
                self._handle_auth(msg, challenge)
                continue
            if self.mode == "paired" and not self._conn_authed:
                self.stats.rejected_messages.append("chưa xác thực")
                self._log("từ chối: client chưa xác thực")
                continue
            if mtype == "verify_response":
                self._handle_response(msg)
            elif mtype in ("hello", "keepalive", "pong"):
                pass

    def _handle_auth(self, msg: dict, challenge: str) -> None:
        expected = hmac.new(self.pairing_key, challenge.encode(), hashlib.sha256).hexdigest()
        if hmac.compare_digest(str(msg.get("proof", "")), expected):
            self._conn_authed = True
            self.stats.authed_clients += 1
            self._log("client xác thực thành công")
        else:
            self._conn_authed = False
            self.stats.rejected_clients += 1
            self._log("client xác thực thất bại")

    def _handle_response(self, msg: dict) -> None:
        rid = msg.get("id")
        with self._lock:
            pending = self._pending.get(rid)
        if not pending:
            self.stats.rejected_messages.append(f"phản hồi cho id lạ: {rid}")
            self._log(f"phản hồi cho yêu cầu không tồn tại: {rid}")
            return
        pending["response"] = msg
        pending["event"].set()

    # ---------- phía app: gọi để yêu cầu xác minh ----------

    def request_verify(self, action: str, timeout_sec: float = 5.0) -> VerifyResult:
        if not self._conn:
            return VerifyResult(False, "chưa có extension nối vào")
        rid = uuid.uuid4().hex
        with self._lock:
            if rid in self._seen_request_ids:
                return VerifyResult(False, "trùng request id")
            self._seen_request_ids.add(rid)
            event = threading.Event()
            self._pending[rid] = {"event": event, "response": None, "action": action}
        started = time.time()
        self._conn.send_text(json.dumps({"type": "verify_request", "id": rid, "action": action}))
        got = event.wait(timeout_sec)
        elapsed = int((time.time() - started) * 1000)
        with self._lock:
            pending = self._pending.pop(rid, None)
        if not got or not pending or not pending["response"]:
            return VerifyResult(False, "hết thời gian chờ xác minh", elapsed_ms=elapsed)
        response = pending["response"]
        if response.get("error"):
            return VerifyResult(False, f"extension báo lỗi: {response['error']}", elapsed_ms=elapsed)
        token = response.get("token")
        if not token:
            return VerifyResult(False, "phản hồi thiếu token", elapsed_ms=elapsed)
        ok, reason = verify_token(
            token,
            expect_request_id=rid,
            expect_action=action,
            replay=self._replay,
        )
        return VerifyResult(ok, reason, token=token if ok else None, elapsed_ms=elapsed)

    def validate_external_token(self, token: str, request_id: str, action: str) -> tuple[bool, str]:
        """Cho test kiểm tra thẳng vòng đời token mà không cần đi qua WS."""
        return verify_token(token, expect_request_id=request_id, expect_action=action, replay=self._replay)
