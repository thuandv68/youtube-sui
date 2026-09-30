"""Mock Flow API bridge for local architecture tests.

This test bridge intentionally does not call Google Flow or any private API. It
keeps the same app-facing shape as FlowBridgeClient so VideoRunner can exercise
the queue, fake captcha-token handoff, video payload download, CSV write-back,
and recovery behavior without touching the real service.

Enable from the VEO3 page: "Tùy chọn" → "Chế độ test" (see switchable_bridge.py).

Optional knobs:

    YTS_MOCK_CAPTCHA_TOKEN=fake-token
    YTS_MOCK_GENERATION_MS=1200
"""

from __future__ import annotations

import base64
import os
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from PySide6.QtCore import QObject, QTimer, Signal

from providers.google_flow.bridge_client import BRIDGE_READY

BridgeCallback = Callable[[dict[str, Any] | None, str], None]


def _env_int(name: str, default: int, *, low: int, high: int) -> int:
    try:
        value = int(os.getenv(name, ""))
    except ValueError:
        return default
    return max(low, min(high, value))


def _box(kind: bytes, payload: bytes) -> bytes:
    return (len(payload) + 8).to_bytes(4, "big") + kind + payload


def _mock_mp4(width: int = 1280, height: int = 720, duration_ms: int = 4011) -> bytes:
    """Return a tiny MP4-like payload accepted by the app's pure-Python probe."""
    ftyp = _box(b"ftyp", b"isom" + (0).to_bytes(4, "big") + b"isomiso2mp41")
    mvhd = _box(
        b"mvhd",
        b"\x00\x00\x00\x00"
        + (0).to_bytes(4, "big")
        + (0).to_bytes(4, "big")
        + (1000).to_bytes(4, "big")
        + int(duration_ms).to_bytes(4, "big")
        + b"\x00\x01\x00\x00"
        + b"\x01\x00\x00\x00"
        + b"\x00" * 72,
    )
    tkhd = _box(
        b"tkhd",
        b"\x00\x00\x00\x07"
        + b"\x00" * 76
        + (int(width) << 16).to_bytes(4, "big")
        + (int(height) << 16).to_bytes(4, "big"),
    )
    hdlr = _box(
        b"hdlr",
        b"\x00\x00\x00\x00"
        + b"\x00\x00\x00\x00"
        + b"vide"
        + b"\x00" * 12
        + b"MockVideo\x00",
    )
    mdia = _box(b"mdia", hdlr)
    trak = _box(b"trak", tkhd + mdia)
    moov = _box(b"moov", mvhd + trak)
    mdat = _box(b"mdat", b"mock-flow-api-video-payload\x00")
    return ftyp + moov + mdat


@dataclass
class _MockJob:
    job_id: str
    options: dict[str, Any]
    captcha_token: str
    status: str = "running"
    started_at: int = field(default_factory=lambda: int(time.time() * 1000))
    finished_at: int = 0
    media_id: str = ""
    mime_type: str = "video/mp4"
    b64: str = ""
    error: dict[str, str] | None = None

    def item(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "jobId": self.job_id,
            "kind": "video",
            "status": self.status,
            "startedAt": self.started_at,
        }
        if self.finished_at:
            out["finishedAt"] = self.finished_at
        if self.media_id:
            out["mediaId"] = self.media_id
        if self.mime_type:
            out["mimeType"] = self.mime_type
        if self.b64:
            out["base64Length"] = len(self.b64)
        if self.error:
            out["error"] = self.error
        return out


class FakeCaptchaTokenProvider:
    """Small stand-in for a future extension/local-token adapter."""

    def request_token(self, action: str) -> str:
        token = os.getenv("YTS_MOCK_CAPTCHA_TOKEN", "fake-captcha-token-for-local-test")
        return f"{token}:{action}:{int(time.time())}"


class MockFlowApiBridgeClient(QObject):
    """In-process mock for an app -> captcha token -> Flow API style bridge."""

    state_changed = Signal(str, str)
    page_reset = Signal(str)
    diag = Signal(str)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.state = BRIDGE_READY
        self.message = "Bridge giả lập sẵn sàng (không gọi Flow)"
        self.tool_url = "mock://flow-api"
        self._token_provider = FakeCaptchaTokenProvider()
        self._jobs: dict[str, _MockJob] = {}
        self._generation_ms = _env_int("YTS_MOCK_GENERATION_MS", 1200, low=0, high=60_000)
        QTimer.singleShot(0, lambda: self.state_changed.emit(self.state, self.message))

    @property
    def is_connected(self) -> bool:
        return True

    def set_options(self, *, pairing: bool, auto_reconnect: bool) -> None:
        self.diag.emit(f"mock ignores bridge options: pairing={pairing} auto_reconnect={auto_reconnect}")

    def ensure_ready(self, tool_url: str, callback: Callable[[bool, str], None]) -> None:
        self.tool_url = tool_url or self.tool_url
        self.diag.emit(f"mock ensure_ready tool_url={self.tool_url}")
        QTimer.singleShot(0, lambda: callback(True, self.message))

    def reconnect(self, reason: str) -> None:
        self.diag.emit(f"mock reconnect requested: {reason}")
        self.page_reset.emit(f"mock reconnect: {reason}")

    def clear_cache_and_reload(self, callback: Callable[[bool, str], None]) -> None:
        self.diag.emit("mock clear_cache_and_reload")
        QTimer.singleShot(0, lambda: callback(True, self.message))

    def start_video(self, job_id: str, options: dict[str, Any], callback: BridgeCallback) -> None:
        def run() -> None:
            if job_id in self._jobs:
                callback({"ok": True, "code": "ALREADY_EXISTS", "message": "already exists", "data": self._jobs[job_id].item()}, "")
                return
            token = self._token_provider.request_token(str(options.get("action") or "IMAGE_GENERATION"))
            job = _MockJob(job_id=job_id, options=dict(options), captcha_token=token, media_id=f"mock-{job_id}")
            self._jobs[job_id] = job
            self.diag.emit(
                "mock startVideo "
                f"job_id={job_id} token_len={len(token)} model={options.get('modelDisplayName')} "
                f"duration={options.get('durationSeconds')} prompt_len={len(str(options.get('prompt') or ''))}"
            )
            callback({"ok": True, "code": "OK", "message": "mock job accepted", "data": job.item()}, "")
            QTimer.singleShot(self._generation_ms, lambda job_id=job_id: self._finish(job_id))

        QTimer.singleShot(0, run)

    def list_jobs(self, callback: BridgeCallback) -> None:
        QTimer.singleShot(0, lambda: callback({"ok": True, "code": "OK", "message": "mock jobs", "data": [j.item() for j in self._jobs.values()]}, ""))

    def read_chunk(self, job_id: str, offset: int, length: int, callback: BridgeCallback) -> None:
        def run() -> None:
            job = self._jobs.get(job_id)
            if job is None or not job.b64:
                callback({"ok": False, "code": "NOT_FOUND", "message": "mock data not found"}, "")
                return
            chunk = job.b64[int(offset): int(offset) + int(length)]
            callback({"ok": True, "code": "OK", "message": "mock chunk", "data": {"chunk": chunk, "offset": int(offset), "total": len(job.b64)}}, "")

        QTimer.singleShot(0, run)

    def release(self, job_id: str, callback: BridgeCallback) -> None:
        def run() -> None:
            job = self._jobs.get(job_id)
            if job is not None:
                job.b64 = ""
            callback({"ok": True, "code": "OK", "message": "mock released"}, "")

        QTimer.singleShot(0, run)

    def _finish(self, job_id: str) -> None:
        job = self._jobs.get(job_id)
        if job is None or job.status != "running":
            return
        payload = _mock_mp4()
        job.b64 = base64.b64encode(payload).decode("ascii")
        job.status = "done"
        job.finished_at = int(time.time() * 1000)
        self.diag.emit(f"mock job done job_id={job_id} bytes={len(payload)} base64={len(job.b64)}")
