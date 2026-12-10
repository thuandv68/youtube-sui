"""Giám sát / điều khiển app youtube-suite đang chạy (dù ai mở nó). Đọc cổng + token từ data/live/control.json.

    python dev_scripts/ctl.py status                 # trạng thái đầy đủ (JSON)
    python dev_scripts/ctl.py log [n]                # n dòng Nhật ký cuối (mặc định 80)
    python dev_scripts/ctl.py shot                   # chụp cửa sổ app -> data/live/screenshot.png
    python dev_scripts/ctl.py show muse|muse_login|meta_login|search|veo3|envato|flow
    python dev_scripts/ctl.py start [csv]            # Muse: bắt đầu tạo mọi video chưa có (TỐN HẠN MỨC)
    python dev_scripts/ctl.py stop                   # Muse: dừng gửi tin mới
    python dev_scripts/ctl.py retry                  # Muse: chạy lại các video lỗi
    python dev_scripts/ctl.py mode muse|muse2|muse3|meta|both
    python dev_scripts/ctl.py batch 4
    python dev_scripts/ctl.py switch <lane> <id|tên tài khoản>
    python dev_scripts/ctl.py check-accounts
    python dev_scripts/ctl.py eval "<python>"        # chạy trên luồng GUI; w = MainWindow, gán result=... để trả về
"""

from __future__ import annotations

import json
import sys
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONTROL = ROOT / "data" / "live" / "control.json"


def call(method: str, path: str, body: dict | None = None, timeout: float = 30) -> dict:
    try:
        info = json.loads(CONTROL.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"ok": False, "error": f"không đọc được {CONTROL} - app chưa mở (hoặc bản cũ chưa có điều khiển)"}
    if not info.get("port"):
        return {"ok": False, "error": "app không mở được cổng điều khiển", "status_file": info.get("status_file")}
    data = json.dumps(body or {}).encode("utf-8") if method == "POST" else None
    request = urllib.request.Request(
        f"http://127.0.0.1:{info['port']}{path}", data=data, method=method,
        headers={"X-Token": info["token"], "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return json.loads(exc.read().decode("utf-8") or "{}") | {"http": exc.code}
    except (urllib.error.URLError, OSError) as exc:
        return {"ok": False, "error": f"không kết nối được app pid={info.get('pid')} ({exc}); có thể app đã tắt/treo",
                "status_file": info.get("status_file"), "live_log": info.get("live_log")}


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__)
        return 1
    sys.stdout.reconfigure(encoding="utf-8")
    cmd, rest = argv[0], argv[1:]
    if cmd == "status":
        result = call("GET", "/status")
    elif cmd == "log":
        result = call("GET", f"/log?n={int(rest[0]) if rest else 80}")
        if result.get("ok"):
            print("\n".join(result["lines"]))
            return 0
    elif cmd == "shot":
        result = call("GET", "/screenshot")
    elif cmd == "show":
        result = call("POST", "/show", {"page": rest[0] if rest else ""})
    elif cmd == "start":
        result = call("POST", "/muse/start", {"csv": rest[0] if rest else ""})
    elif cmd == "stop":
        result = call("POST", "/muse/stop")
    elif cmd == "retry":
        result = call("POST", "/muse/retry-errors")
    elif cmd == "mode":
        result = call("POST", "/muse/mode", {"mode": rest[0] if rest else ""})
    elif cmd == "batch":
        result = call("POST", "/muse/batch-size", {"size": int(rest[0])})
    elif cmd == "switch":
        result = call("POST", "/muse/switch-account", {"lane": int(rest[0]), "account": " ".join(rest[1:])})
    elif cmd == "check-accounts":
        result = call("POST", "/muse/check-accounts")
    elif cmd == "eval":
        result = call("POST", "/eval", {"code": " ".join(rest) if rest else sys.stdin.read()})
    else:
        print(__doc__)
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=1))
    return 0 if result.get("ok") else 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
