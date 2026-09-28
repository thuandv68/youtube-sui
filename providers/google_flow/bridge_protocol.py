"""Giao thức app ↔ tool YTS Bridge: ghép cặp phiên, kiểm tra thông điệp, backoff kết nối lại.

Thuần Python (không Qt) để kiểm thử được. Rút từ nghiên cứu `docs/research/local-bridge-study.md`,
chỉ lấy phần áp dụng được cho kênh hiện có (app chạy JavaScript vào frame tool qua QtWebEngine,
không mở cổng mạng nào):

- Ghép cặp phiên: khi thấy bridge, app ghi một mã phiên ngẫu nhiên (không ghi đè được) vào frame
  tool; mọi lời gọi sau đó kiểm tra mã này trước khi chạy. Frame bị tải lại/thay thế → mã mất →
  app biết đã mất phiên thay vì gọi nhầm vào một bridge mới (mất danh sách job).
  Đây là ràng buộc phiên, KHÔNG chống được script độc hại chạy cùng frame (script đó đọc được mã).
- Kiểm tra thông điệp: kết quả bridge phải đúng schema từng hàm, sai thì bỏ và báo lỗi rõ.
- Backoff: mở lại tool khi lỗi tạm thời, thời gian chờ tăng dần có jitter và giới hạn số lần.
"""

from __future__ import annotations

import json
import random
import re
import secrets
from dataclasses import dataclass
from typing import Any, Callable

SESSION_GLOBAL = "__ytsAppSession"
SESSION_MISMATCH = "session_mismatch"
JOB_STATUSES = {"running", "done", "error"}
MAX_TEXT_CHARS = 4000
MAX_JOB_ID_CHARS = 200
_B64_RE = re.compile(r"^[A-Za-z0-9+/]*={0,2}$")


def new_session_token() -> str:
    return secrets.token_hex(16)


def pair_script(token: str) -> str:
    """JS ghép cặp: ghi mã phiên nếu frame chưa có; trả paired=false nếu frame đã thuộc phiên khác."""
    tok = json.dumps(token)
    name = json.dumps(SESSION_GLOBAL)
    return (
        "(() => { try {"
        f" const cur = window[{name}];"
        " if (cur === undefined) {"
        f"  Object.defineProperty(window, {name}, {{ value: {tok}, writable: false, configurable: false, enumerable: false }});"
        "  return JSON.stringify({ paired: true, fresh: true }); }"
        f" return JSON.stringify({{ paired: cur === {tok}, fresh: false }});"
        " } catch (e) { return JSON.stringify({ paired: false, error: String(e) }); } })()"
    )


def wrap_call(expr: str, token: str = "") -> str:
    """Bọc lời gọi bridge: không throw ra Qt, phát hiện Promise, kiểm mã phiên nếu đã ghép cặp."""
    check = ""
    if token:
        check = (
            f" if (window[{json.dumps(SESSION_GLOBAL)}] !== {json.dumps(token)})"
            f" return JSON.stringify({{ __error: {json.dumps(SESSION_MISMATCH)} }});"
        )
    return (
        "(() => { const b = window.ytsBridge;"
        " if (!b) return JSON.stringify({ __error: 'ytsBridge missing' });"
        + check
        + f" try {{ const r = {expr};"
        " if (r && typeof r.then === 'function') return JSON.stringify({ __error: 'bridge returned Promise' });"
        " return JSON.stringify({ result: r });"
        " } catch (e) { return JSON.stringify({ __error: String(e && e.name) + ': ' + String(e && e.message) }); } })()"
    )


def parse_envelope(raw: Any) -> dict[str, Any]:
    """JSON trả về từ runJavaScript → dict; hỏng/không phải object → {}."""
    try:
        data = json.loads(raw) if isinstance(raw, str) else {}
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _text(value: Any) -> str:
    return str(value)[:MAX_TEXT_CHARS] if value is not None else ""


def validate_result(method: str, result: Any, request: dict[str, Any] | None = None) -> tuple[dict[str, Any] | None, str]:
    """Kiểm schema kết quả bridge. Trả (kết quả đã chuẩn hóa, "") hoặc (None, lý do sai).

    `ok=false` là thông điệp hợp lệ (bridge báo lỗi nghiệp vụ); chỉ kiểm phần data khi ok=true.
    """
    if not isinstance(result, dict):
        return None, f"{method}: kết quả không phải object"
    if not isinstance(result.get("ok"), bool):
        return None, f"{method}: thiếu trường ok kiểu boolean"
    clean: dict[str, Any] = {
        "ok": result["ok"],
        "code": _text(result.get("code")),
        "message": _text(result.get("message")),
    }
    if not clean["ok"]:
        return clean, ""
    data = result.get("data")
    if method == "listJobs":
        if not isinstance(data, list):
            return None, "listJobs: data phải là mảng"
        items, dropped = [], 0
        for item in data:
            normalized = _validate_job_item(item)
            if normalized is None:
                dropped += 1
            else:
                items.append(normalized)
        clean["data"] = items
        clean["dropped"] = dropped
        return clean, ""
    if method == "readChunk":
        return _validate_chunk(clean, data, request or {})
    if data is not None:
        clean["data"] = data
    return clean, ""


def _validate_job_item(item: Any) -> dict[str, Any] | None:
    if not isinstance(item, dict):
        return None
    job_id = item.get("jobId")
    status = item.get("status")
    if not isinstance(job_id, str) or not job_id or len(job_id) > MAX_JOB_ID_CHARS:
        return None
    if status not in JOB_STATUSES:
        return None
    clean = dict(item)
    error = item.get("error")
    if error is not None and not isinstance(error, dict):
        clean["error"] = {"name": "Error", "message": _text(error)}
    elif isinstance(error, dict):
        clean["error"] = {"name": _text(error.get("name")), "message": _text(error.get("message"))}
    return clean


def _validate_chunk(clean: dict[str, Any], data: Any, request: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
    if not isinstance(data, dict):
        return None, "readChunk: data phải là object"
    chunk = data.get("chunk")
    total = data.get("total")
    if not isinstance(chunk, str) or not _B64_RE.match(chunk):
        return None, "readChunk: chunk không phải base64"
    if not isinstance(total, int) or isinstance(total, bool) or total < 0:
        return None, "readChunk: total không hợp lệ"
    want_offset = request.get("offset")
    want_length = request.get("length")
    offset = data.get("offset", want_offset)
    if want_offset is not None and offset != want_offset:
        return None, f"readChunk: offset trả về {offset} khác yêu cầu {want_offset}"
    if want_length is not None and len(chunk) > int(want_length):
        return None, "readChunk: chunk dài hơn yêu cầu"
    if want_offset is not None and int(want_offset) + len(chunk) > total:
        return None, "readChunk: chunk vượt quá total"
    clean["data"] = {"chunk": chunk, "offset": offset, "total": total}
    return clean, ""


@dataclass
class Backoff:
    """Thời gian chờ trước lần kết nối lại thứ n: base * factor^n (tối đa max_delay), ±jitter."""

    base: float = 5.0
    factor: float = 2.0
    max_delay: float = 120.0
    max_attempts: int = 5
    jitter: float = 0.2
    attempts: int = 0

    def next_delay(self, rand: Callable[[], float] = random.random) -> float | None:
        """Giây cần chờ; None nếu đã hết số lần thử."""
        if self.attempts >= self.max_attempts:
            return None
        delay = min(self.max_delay, self.base * (self.factor ** self.attempts))
        delay *= 1 + self.jitter * (2 * rand() - 1)
        self.attempts += 1
        return round(max(0.0, delay), 1)

    def reset(self) -> None:
        self.attempts = 0
