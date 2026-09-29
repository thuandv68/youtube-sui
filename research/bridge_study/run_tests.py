"""Chạy toàn bộ kịch bản nghiên cứu và in báo cáo.

    python research/bridge_study/run_tests.py

Không cần trình duyệt: FakeExtension (Python) nói cùng giao thức WS với bridge.
Mỗi kịch bản ghi rõ QUAN SÁT được, phân biệt với giả thuyết ở cuối.
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from bridge_server import BridgeServer
from fake_extension import FakeExtension
from issuer import ReplayStore, issue_token, verify_token

PAIRING_KEY = b"pairing-key-demo"
WRONG_KEY = b"khong-biet-khoa"
results: list[tuple[str, bool, str]] = []


def check(name: str, passed: bool, detail: str = "") -> None:
    results.append((name, passed, detail))
    mark = "PASS" if passed else "FAIL"
    print(f"[{mark}] {name}" + (f" — {detail}" if detail else ""))


def _wait_conn(bridge: BridgeServer, timeout: float = 2.0) -> None:
    start = time.time()
    while bridge._conn is None and time.time() - start < timeout:
        time.sleep(0.02)


def _wait_authed(bridge: BridgeServer, timeout: float = 2.0) -> None:
    start = time.time()
    while not bridge._conn_authed and time.time() - start < timeout:
        time.sleep(0.02)


# ── Nhóm 1: luồng bình thường ──────────────────────────────────────────
def test_happy_path() -> None:
    bridge = BridgeServer(mode="open")
    port = bridge.start()
    ext = FakeExtension("127.0.0.1", port)
    ext.connect()
    _wait_conn(bridge)
    res = bridge.request_verify("IMAGE_GENERATION")
    check("1. Luồng bình thường: yêu cầu → xác nhận → token hợp lệ",
          res.ok, f"reason={res.reason}, {res.elapsed_ms}ms")
    ext.close()
    bridge.stop()


# ── Nhóm 2: vòng đời token (không cần WS) ──────────────────────────────
def test_token_lifecycle() -> None:
    replay = ReplayStore()
    now = time.time()
    tok = issue_token("req-1", "ACT", ttl_sec=30, now=now)

    ok, _ = verify_token(tok, expect_request_id="req-1", expect_action="ACT", replay=replay, now=now + 1)
    check("2a. Token đúng hạn + đúng yêu cầu → chấp nhận", ok)

    expired = issue_token("req-2", "ACT", ttl_sec=5, now=now)
    ok, reason = verify_token(expired, expect_request_id="req-2", expect_action="ACT", replay=ReplayStore(), now=now + 10)
    check("2b. Token hết hạn → từ chối", (not ok) and reason == "token hết hạn", reason)

    ok, reason = verify_token(tok, expect_request_id="req-KHAC", expect_action="ACT", replay=ReplayStore(), now=now + 1)
    check("2c. Token dùng cho yêu cầu khác → từ chối", (not ok) and "khớp yêu cầu" in reason, reason)

    r2 = ReplayStore()
    verify_token(tok, expect_request_id="req-1", expect_action="ACT", replay=r2, now=now + 1)
    ok, reason = verify_token(tok, expect_request_id="req-1", expect_action="ACT", replay=r2, now=now + 1)
    check("2d. Dùng lại token (replay) → từ chối", (not ok) and "replay" in reason, reason)

    tampered = tok[:-3] + ("aaa" if not tok.endswith("aaa") else "bbb")
    ok, reason = verify_token(tampered, expect_request_id="req-1", expect_action="ACT", replay=ReplayStore(), now=now + 1)
    check("2e. Token bị sửa chữ ký → từ chối", (not ok) and "chữ ký" in reason, reason)


# ── Nhóm 3: bridge không xác thực vs có khóa ghép cặp ──────────────────
def test_open_bridge_trusts_rogue() -> None:
    bridge = BridgeServer(mode="open")
    port = bridge.start()
    rogue = FakeExtension("127.0.0.1", port)  # không có khóa, vẫn nối
    rogue.connect()
    _wait_conn(bridge)
    res = bridge.request_verify("IMAGE_GENERATION")
    check("3a. Bridge 'open': tiến trình lạ (không khóa) vẫn phục vụ được",
          res.ok, "→ đây là rủi ro của extension thật")
    rogue.close()
    bridge.stop()


def test_paired_bridge_rejects_rogue() -> None:
    bridge = BridgeServer(mode="paired", pairing_key=PAIRING_KEY)
    port = bridge.start()
    rogue = FakeExtension("127.0.0.1", port, pairing_key=WRONG_KEY)
    rogue.connect()
    _wait_conn(bridge)
    time.sleep(0.3)  # cho challenge/auth chạy
    res = bridge.request_verify("IMAGE_GENERATION", timeout_sec=1.5)
    passed = (not res.ok) and bridge.stats.rejected_clients >= 1
    check("3b. Bridge 'paired': tiến trình sai khóa bị từ chối",
          passed, f"rejected_clients={bridge.stats.rejected_clients}")
    rogue.close()
    bridge.stop()


def test_paired_bridge_accepts_valid() -> None:
    bridge = BridgeServer(mode="paired", pairing_key=PAIRING_KEY)
    port = bridge.start()
    ext = FakeExtension("127.0.0.1", port, pairing_key=PAIRING_KEY)
    ext.connect()
    _wait_conn(bridge)
    _wait_authed(bridge)
    res = bridge.request_verify("IMAGE_GENERATION")
    check("3c. Bridge 'paired': đúng khóa → phục vụ bình thường", res.ok, res.reason)
    ext.close()
    bridge.stop()


def test_message_type_allowlist() -> None:
    bridge = BridgeServer(mode="paired", pairing_key=PAIRING_KEY)
    port = bridge.start()
    ext = FakeExtension("127.0.0.1", port, pairing_key=PAIRING_KEY)
    ext.connect()
    _wait_conn(bridge)
    _wait_authed(bridge)
    ext.send_raw('{"type": "run_shell", "cmd": "rm -rf /"}')
    time.sleep(0.3)
    rejected = any("run_shell" in m for m in bridge.stats.rejected_messages)
    check("3d. Bridge 'paired' chỉ nhận loại thông điệp trong allowlist",
          rejected, f"rejected={bridge.stats.rejected_messages}")
    ext.close()
    bridge.stop()


# ── Nhóm 4: bền vững ───────────────────────────────────────────────────
def test_disconnect_midrequest() -> None:
    bridge = BridgeServer(mode="open")
    port = bridge.start()
    ext = FakeExtension("127.0.0.1", port, auto_respond=False,
                        on_request=lambda msg: ext.close())
    ext.connect()
    _wait_conn(bridge)
    res = bridge.request_verify("IMAGE_GENERATION", timeout_sec=1.5)
    check("4a. Ngắt kết nối giữa chừng → app báo lỗi, không treo",
          (not res.ok), res.reason)
    bridge.stop()


def test_response_timeout() -> None:
    bridge = BridgeServer(mode="open")
    port = bridge.start()
    ext = FakeExtension("127.0.0.1", port, auto_respond=False)  # nhận nhưng không trả
    ext.connect()
    _wait_conn(bridge)
    res = bridge.request_verify("IMAGE_GENERATION", timeout_sec=0.6)
    check("4b. Extension không trả lời → hết thời gian chờ",
          (not res.ok) and "thời gian" in res.reason, f"{res.elapsed_ms}ms")
    ext.close()
    bridge.stop()


def test_malformed_json_ignored() -> None:
    bridge = BridgeServer(mode="open")
    port = bridge.start()
    ext = FakeExtension("127.0.0.1", port, auto_respond=True)
    ext.connect()
    _wait_conn(bridge)
    ext.send_raw("{khong-phai-json")
    time.sleep(0.2)
    res = bridge.request_verify("IMAGE_GENERATION")  # vẫn phục vụ được sau JSON hỏng
    passed = res.ok and any("json hỏng" in m for m in bridge.stats.rejected_messages)
    check("4c. Thông điệp sai định dạng bị bỏ qua, không sập bridge", passed)
    ext.close()
    bridge.stop()


def test_duplicate_response_ignored() -> None:
    bridge = BridgeServer(mode="open")
    port = bridge.start()
    seen_ids: list[str] = []

    def dup(msg: dict) -> None:
        rid = msg["id"]
        seen_ids.append(rid)
        tok = issue_token(rid, msg["action"])
        # phản hồi lần 1 (hợp lệ), rồi gửi lại lần 2 SAU khi yêu cầu đã đóng
        ext.send_raw('{"type":"verify_response","id":"%s","token":"%s"}' % (rid, tok))
        time.sleep(0.3)
        ext.send_raw('{"type":"verify_response","id":"%s","token":"%s"}' % (rid, tok))

    ext = FakeExtension("127.0.0.1", port, auto_respond=False, on_request=dup)
    ext.connect()
    _wait_conn(bridge)
    res = bridge.request_verify("IMAGE_GENERATION")
    time.sleep(0.4)  # chờ phản hồi trùng tới sau khi yêu cầu đã đóng
    dup_rejected = any("id lạ" in m for m in bridge.stats.rejected_messages)
    check("4d. Phản hồi trùng cho yêu cầu đã đóng → bị bỏ, lần đầu vẫn hợp lệ",
          res.ok and dup_rejected, f"reason={res.reason}, rejected={bridge.stats.rejected_messages}")
    ext.close()
    bridge.stop()


def test_unauthorized_process_before_auth() -> None:
    bridge = BridgeServer(mode="paired", pairing_key=PAIRING_KEY)
    port = bridge.start()
    # tiến trình lạ: nối và gửi verify_response giả mà chưa auth
    rogue = FakeExtension("127.0.0.1", port, pairing_key=None, auto_respond=False)
    rogue.connect()
    _wait_conn(bridge)
    rogue.send_raw('{"type":"verify_response","id":"bat-ky","token":"gia"}')
    time.sleep(0.3)
    passed = any("chưa xác thực" in m for m in bridge.stats.rejected_messages)
    check("4e. Tiến trình chưa xác thực gửi phản hồi → bị từ chối",
          passed, f"rejected={bridge.stats.rejected_messages}")
    rogue.close()
    bridge.stop()


def main() -> int:
    print("=== Nghiên cứu bridge localhost (token GIẢ, không dùng Flow/Google) ===\n")
    for fn in [
        test_happy_path,
        test_token_lifecycle,
        test_open_bridge_trusts_rogue,
        test_paired_bridge_rejects_rogue,
        test_paired_bridge_accepts_valid,
        test_message_type_allowlist,
        test_disconnect_midrequest,
        test_response_timeout,
        test_malformed_json_ignored,
        test_duplicate_response_ignored,
        test_unauthorized_process_before_auth,
    ]:
        try:
            fn()
        except Exception as exc:  # noqa: BLE001
            check(fn.__name__, False, f"NGOẠI LỆ: {exc!r}")

    passed = sum(1 for _, ok, _ in results if ok)
    print(f"\n=== {passed}/{len(results)} kịch bản PASS ===")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
