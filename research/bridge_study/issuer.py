"""Nhà phát hành token GIẢ cho nghiên cứu localhost.

KHÔNG liên quan reCAPTCHA của Google. Token ở đây là bản ghi JSON tự ký HMAC bằng một
khóa demo, chỉ để nghiên cứu vòng đời (hết hạn, ràng buộc yêu cầu, chống dùng lại).
Trang web thử nghiệm đóng vai "nơi người dùng bấm xác nhận" và phát token này.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import time

# Khóa demo dùng chung giữa trang thử nghiệm và bộ kiểm tra (chỉ cho nghiên cứu localhost).
ISSUER_SECRET = b"demo-issuer-secret-not-a-real-key"
DEFAULT_TTL_SEC = 30


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def _unb64(text: str) -> bytes:
    pad = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(text + pad)


def issue_token(request_id: str, action: str, ttl_sec: int = DEFAULT_TTL_SEC, now: float | None = None) -> str:
    now = time.time() if now is None else now
    payload = {
        "rid": request_id,
        "action": action,
        "iat": round(now, 3),
        "exp": round(now + ttl_sec, 3),
        "nonce": os.urandom(8).hex(),
    }
    body = _b64(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    sig = _b64(hmac.new(ISSUER_SECRET, body.encode("ascii"), hashlib.sha256).digest())
    return f"{body}.{sig}"


class ReplayStore:
    """Nhớ các nonce đã dùng để chặn dùng lại token."""

    def __init__(self) -> None:
        self._seen: set[str] = set()

    def check_and_record(self, nonce: str) -> bool:
        if nonce in self._seen:
            return False
        self._seen.add(nonce)
        return True


def verify_token(
    token: str,
    *,
    expect_request_id: str,
    expect_action: str,
    replay: ReplayStore,
    now: float | None = None,
) -> tuple[bool, str]:
    """Trả (hợp lệ, lý do). Kiểm tra chữ ký, hết hạn, đúng yêu cầu, chống dùng lại."""
    now = time.time() if now is None else now
    try:
        body, sig = token.split(".", 1)
    except ValueError:
        return False, "định dạng token sai"
    expected_sig = _b64(hmac.new(ISSUER_SECRET, body.encode("ascii"), hashlib.sha256).digest())
    if not hmac.compare_digest(sig, expected_sig):
        return False, "chữ ký không hợp lệ"
    try:
        payload = json.loads(_unb64(body))
    except (ValueError, json.JSONDecodeError):
        return False, "payload hỏng"
    if now >= float(payload.get("exp", 0)):
        return False, "token hết hạn"
    if payload.get("rid") != expect_request_id:
        return False, "token không khớp yêu cầu"
    if payload.get("action") != expect_action:
        return False, "action không khớp"
    if not replay.check_and_record(str(payload.get("nonce"))):
        return False, "token đã dùng (replay)"
    return True, "ok"
