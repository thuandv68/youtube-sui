"""App demo cho phần trình duyệt: mở bridge ở cổng cố định 17800 rồi yêu cầu xác minh.

    python research/bridge_study/demo_server.py [open|paired]

Chờ extension MOCK nối vào, cứ 8s gửi một verify_request và in kết quả kiểm tra token giả.
Dùng cùng issuer với trang thử nghiệm nên token do người dùng bấm xác nhận sẽ hợp lệ.
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from bridge_server import BridgeServer

PORT = 17800
PAIRING_KEY = b"pairing-key-demo"


def main() -> int:
    mode = sys.argv[1] if len(sys.argv) > 1 else "open"
    bridge = BridgeServer(mode=mode, pairing_key=PAIRING_KEY)
    bridge.start("127.0.0.1", PORT)
    print(f"Bridge '{mode}' đang nghe ws://127.0.0.1:{PORT}")
    print("Bước: 1) python -m http.server 8000 trong thư mục verify_page")
    print("      2) mở http://127.0.0.1:8000 trên Chrome")
    print("      3) nạp extension/ ở chrome://extensions (Developer mode → Load unpacked)")
    print("      4) mỗi 8s app gửi yêu cầu; bấm 'Tôi xác nhận' trên trang để phát token giả.\n")
    try:
        while True:
            time.sleep(8)
            if bridge._conn is None:
                print("… chưa có extension nối vào")
                continue
            res = bridge.request_verify("IMAGE_GENERATION", timeout_sec=60)
            status = "HỢP LỆ" if res.ok else "TỪ CHỐI"
            print(f"[{time.strftime('%H:%M:%S')}] token {status} · {res.reason} · {res.elapsed_ms}ms")
    except KeyboardInterrupt:
        bridge.stop()
        print("\nĐã dừng.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
