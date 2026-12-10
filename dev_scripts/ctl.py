"""Giám sát / điều khiển app youtube-suite đang chạy (dù ai mở nó). Đọc cổng + token từ data/live/control.json.

    python dev_scripts/ctl.py [state]                # APP ĐANG MỞ / ĐÃ ĐÓNG / CRASH / TREO + tóm tắt (chạy cái này trước)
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
LIVE = ROOT / "data" / "live"
CONTROL = LIVE / "control.json"
INSTANCE = ROOT / "data" / "app_instance.json"

# Mã thoát của lệnh state.
EXIT_OPEN, EXIT_CLOSED, EXIT_CRASHED, EXIT_HUNG, EXIT_NO_CONTROL = 0, 3, 4, 5, 6


def _read_json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _alive(pid: object) -> bool:
    if not isinstance(pid, int):
        return False
    sys.path.insert(0, str(ROOT))
    from app.instance_guard import _process_creation_time

    return _process_creation_time(pid) is not None


def _summary(st: dict) -> list[str]:
    muse = st.get("muse", {})
    lines = [f"pid={st.get('pid')} v{st.get('version')} mở được {st.get('uptime_min')} phút, đang ở trang {st.get('page')}"]
    jobs = ", ".join(f"{k}={v}" for k, v in muse.get("jobs", {}).items()) or "chưa nạp CSV"
    run = "ĐANG TẠO" if muse.get("running") else "không chạy"
    lines.append(f"Muse: {run} · chế độ {muse.get('mode')} · {muse.get('batch_size')} prompt/tin · hàng đợi {muse.get('queued')} · {jobs}")
    if muse.get("csv"):
        lines.append(f"  CSV: {muse['csv']}")
    for lane in muse.get("lanes", []):
        if not lane.get("in_mode"):
            continue
        acc = lane.get("account") or {}
        flags = [k for k in ("cookie_invalid", "region_blocked") if acc.get(k)]
        if acc.get("video_limit_until"):
            flags.append(f"khóa tới {acc['video_limit_until']}")
        batch = ", ".join(f"{b['id']}:{b['status']}" for b in lane.get("batch", []))
        state = "chạy" if lane.get("running") else ("rút lui" if lane.get("retired") else "rảnh")
        lines.append(f"  {lane.get('name')}: {state} · tài khoản {acc.get('name', '-')} "
                     f"(free {acc.get('free_percent')}%, tokens {acc.get('tokens_percent')}%) {' '.join(flags)}"
                     + (f" · batch {batch} ({lane.get('batch_age_sec')}s)" if batch else ""))
    for err in muse.get("errors", [])[:5]:
        lines.append(f"  lỗi {err['id']} (dòng {err['row']}): {err['error']}")
    foot = st.get("footage", {})
    if foot.get("search_running") or foot.get("download_running"):
        lines.append(f"Footage: search={foot.get('search_running')} download={foot.get('download_running')} {foot.get('progress')} {foot.get('percent')}")
    if st.get("veo3", {}).get("running"):
        lines.append(f"VEO3: đang chạy {st['veo3']}")
    problems = st.get("recent_problems", [])[-5:]
    if problems:
        lines.append("Cảnh báo/lỗi gần nhất:")
        lines += [f"  {p}" for p in problems]
    return lines


def state() -> int:
    """Trả lời: app có đang mở không, có điều khiển được không, đang làm gì."""
    info = _read_json(CONTROL)
    last = _read_json(LIVE / "status.json")
    if not info:
        inst = _read_json(INSTANCE)
        if _alive(inst.get("pid")):
            print(f"APP ĐANG MỞ (pid={inst['pid']}) NHƯNG KHÔNG CÓ KÊNH ĐIỀU KHIỂN: bản đang chạy cũ hơn tính năng này "
                  "hoặc chưa khởi động xong. Chờ vài giây rồi thử lại; nếu vẫn vậy, nhờ người dùng mở lại tool.")
            return EXIT_NO_CONTROL
        print("APP ĐÃ ĐÓNG." + (f" Lần cuối ghi trạng thái lúc {last.get('time')}"
                                 f"{' (đóng bình thường)' if last.get('closing') else ''}." if last else ""))
        return EXIT_CLOSED
    if not _alive(info.get("pid")):
        print(f"APP ĐÃ TẮT ĐỘT NGỘT (crash/bị kill): pid={info.get('pid')} không còn chạy, không dọn control.json.")
        if last:
            print(f"Trạng thái cuối lúc {last.get('time')}:")
            print(chr(10).join(_summary(last)))
        print(f"Xem thêm: {info.get('live_log')} · data/logs/crash/ · data/logs/heartbeat/")
        return EXIT_CRASHED
    result = call("GET", "/status", timeout=30)
    if not result.get("ok"):
        print(f"APP ĐANG MỞ NHƯNG KHÔNG PHẢN HỒI (treo?): pid={info.get('pid')} · {result.get('error')}")
        if last:
            print(f"status.json ghi lần cuối lúc {last.get('time')}.")
        print("Xem data/logs/heartbeat/ (cột gui_lag tăng = luồng giao diện bị treo).")
        return EXIT_HUNG
    print(f"APP ĐANG MỞ, điều khiển được ({info.get('url')}).")
    print(chr(10).join(_summary(result)))
    print(f"Log phiên: {info.get('live_log')}" + (f" · log Muse chi tiết: {result['muse']['detail_log']}" if result.get("muse", {}).get("detail_log") else ""))
    return EXIT_OPEN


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
    sys.stdout.reconfigure(encoding="utf-8")
    if not argv or argv[0] == "state":
        return state()
    if argv[0] in ("-h", "--help", "help"):
        print(__doc__)
        return 0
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
