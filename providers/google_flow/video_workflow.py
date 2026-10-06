"""Client workflow video cho API service.

Các request dạng RPC của nó gửi tới
base URL do người dùng cấu hình, nơi triển khai contract đã ghi trong research.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
from concurrent.futures import Future
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from threading import RLock
from pathlib import Path
from typing import Callable, Protocol
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlsplit
from urllib.request import HTTPRedirectHandler, Request as UrlRequest, build_opener

from providers.google_flow.api_config import GoogleFlowApiConfig, load_api_config
from providers.google_flow.rpc_client import make_request, send_request
from providers.google_flow.rpc_protocol import (
    RPC_ID_CREATE_VIDEO,
    RPC_ID_MEDIA_DETAILS,
    RPC_ID_MEDIA_STATUS,
    find_rpc_result,
    make_video_payload,
    make_progress_payload,
    parse_response,
)

# Mã trạng thái media trong response jwpduf/as29s (vị trí row[5][8][0]).
# Theo research/duong.txt: [2] đang xử lý, [6] lúc vừa tạo, [3] hoàn tất. Mã khác coi là thất bại.
PROCESSING_STATUS_CODES = frozenset({2, 6})
COMPLETED_STATUS_CODES = frozenset({3})

@dataclass(frozen=True)
class VideoGenerationRequest:
    prompt: str
    project_id: str
    model_key: str
    aspect_ratio: int
    count: int = 1


@dataclass(frozen=True)
class VideoGenerationResult:
    task_ids: tuple[str, ...]
    media_ids: tuple[str, ...]
    # Số dư credit sau khi trừ (response YhhmEf [1]); None nếu API không trả.
    credits_left: int | None = None


@dataclass(frozen=True)
class VideoProgress:
    media_id: str
    # processing / completed / failed / unknown
    status: str
    raw: object = None
    status_code: int | None = None


@dataclass(frozen=True)
class VideoPreview:
    media_id: str
    preview_url: str | None = None
    download_url: str | None = None


class CaptchaTokenProvider(Protocol):
    def request_captcha_token(
        self,
        action: str = "IMAGE_GENERATION",
        timeout: float = 30.0,
    ) -> Future[str]: ...


class _AllowedAssetRedirect(HTTPRedirectHandler):
    def __init__(self, allowed_hosts: frozenset[str]) -> None:
        super().__init__()
        self.allowed_hosts = allowed_hosts

    def redirect_request(self, request, response, code, message, headers, new_url):
        parts = urlsplit(new_url)
        if (
            parts.scheme != "https"
            or not parts.hostname
            or parts.hostname.lower() not in self.allowed_hosts
            or parts.username is not None
            or parts.password is not None
        ):
            raise HTTPError(request.full_url, code, "Đích redirect không được phép", headers, response)
        return super().redirect_request(request, response, code, message, headers, new_url)


class GoogleFlowVideoWorkflow:
    """Gọi API video và các URL media đã ký của API đó."""

    def __init__(
        self,
        base_url: str | None = None,
        session_id: str | None = None,
        xsrf_token: str | None = None,
        cookie: str | None = None,
        timeout: float = 20.0,
        asset_allowed_hosts: tuple[str, ...] | None = None,
        api_config: GoogleFlowApiConfig | None = None,
    ) -> None:
        # Link API lấy từ data/google_flow_api.json (xem api_config.py); tham số truyền vào ghi đè.
        config = api_config or load_api_config()
        self.base_url = (base_url or config.base_url).rstrip("/")
        self.batchexecute_path = config.batchexecute_path
        self.session_id = session_id or os.environ.get("FLOW_SESSION_ID", "")
        self.xsrf_token = xsrf_token or os.environ.get("FLOW_XSRF_TOKEN", "")
        self.cookie = cookie or os.environ.get("FLOW_COOKIE", "")
        self._auth_lock = RLock()
        self.timeout = timeout
        self.asset_allowed_hosts = frozenset(asset_allowed_hosts or config.asset_allowed_hosts)
        # Nhận dòng log kỹ thuật (có thể gọi từ worker thread). Không bao giờ ghi token/cookie/chữ ký URL.
        self.on_event: Callable[[str], None] = lambda _message: None

    def _event(self, message: str) -> None:
        try:
            self.on_event(message)
        except Exception:  # noqa: BLE001 - log hỏng không được làm hỏng request
            pass

    def update_auth(
        self,
        *,
        session_id: str | None = None,
        xsrf_token: str | None = None,
        cookie: str | None = None,
    ) -> bool:
        """Cập nhật auth từ extension; không log giá trị nhạy cảm."""
        changed = False
        with self._auth_lock:
            if session_id and session_id != self.session_id:
                self.session_id = session_id
                changed = True
            if xsrf_token and xsrf_token != self.xsrf_token:
                self.xsrf_token = xsrf_token
                changed = True
            if cookie and cookie != self.cookie:
                self.cookie = cookie
                changed = True
        return changed

    def auth_summary(self) -> str:
        with self._auth_lock:
            return (
                f"session={len(self.session_id)} chars "
                f"xsrf={len(self.xsrf_token)} chars "
                f"cookie={len(self.cookie)} chars"
            )

    def _update_auth_from_provider(self, provider: object | None) -> None:
        snapshot_fn = getattr(provider, "auth_snapshot", None)
        if not callable(snapshot_fn):
            return
        snapshot = snapshot_fn()
        if not isinstance(snapshot, dict):
            return
        changed = self.update_auth(
            session_id=_text(snapshot.get("session_id")),
            xsrf_token=_text(snapshot.get("xsrf_token")),
            cookie=_text(snapshot.get("cookie")),
        )
        if changed:
            self._event(f"cập nhật auth từ socket ({self.auth_summary()})")

    def _call_rpc(self, rpc_id: str, project_id: str, payload: object) -> str:
        """Gửi một RPC tới API , trả chuỗi JSON kết quả của rpc_id."""
        with self._auth_lock:
            session_id = self.session_id
            xsrf_token = self.xsrf_token
            cookie = self.cookie
        self._event(
            f"{rpc_id}: auth session={len(session_id)} chars "
            f"xsrf={len(xsrf_token)} chars cookie={len(cookie)} chars"
        )
        http_request = make_request(
            base_url=self.base_url,
            project_id=project_id,
            session_id=session_id,
            xsrf_token=xsrf_token,
            rpc_id=rpc_id,
            payload=payload,
            cookie=cookie,
            path=self.batchexecute_path,
        )
        self._event(f"{rpc_id}: request {_request_debug_summary(http_request)}")
        started = time.monotonic()
        try:
            response_text = send_request(http_request, timeout=self.timeout)
        except HTTPError as error:
            body = _read_error_body(error)
            self._event(f"{rpc_id}: HTTP {error.code} sau {_ms(started)}ms · {body}")
            raise RuntimeError(f"API trả HTTP {error.code} cho {rpc_id}: {body}") from error
        except (URLError, TimeoutError, OSError) as error:
            self._event(f"{rpc_id}: lỗi kết nối sau {_ms(started)}ms · {error!r}")
            raise
        self._event(f"{rpc_id}: HTTP 200 sau {_ms(started)}ms · {len(response_text)} ký tự")
        flow_error = _flow_error_code(response_text)
        if flow_error:
            self._event(f"{rpc_id}: Flow từ chối · {flow_error}")
            raise RuntimeError(_flow_error_message(flow_error))
        rpc_result = find_rpc_result(parse_response(response_text), rpc_id)
        if rpc_result is None:
            self._event(f"{rpc_id}: response không có kết quả · {_snippet(response_text)}")
            raise ValueError(f"Response API không có kết quả {rpc_id}")
        return rpc_result

    def create_video(
        self,
        request: VideoGenerationRequest,
        recaptcha_token: str | Future[str],
        auth_provider: object | None = None,
    ) -> VideoGenerationResult:
        """Tạo video qua API  đã cấu hình.

        Luồng: chờ token được truyền trực tiếp hoặc lấy qua trao đổi WebSocket
        ``captcha_request``/``captcha_response`` với extension , dựng
        payload tương thích YhhmEf, POST tới ``base_url`` rồi parse task/media ID.
        Method này không gửi request nào tới endpoint API của Google Flow.

        ``request`` phải có:
        - ``prompt``: nội dung prompt, không rỗng.
        - ``project_id``: ID project đích; cũng dùng trong source path của request.
        - ``model_key``: key cấu hình model, ví dụ ``abra_t2v_6s_360p``.
        - ``aspect_ratio``: ``1`` cho 9:16 hoặc ``2`` cho 16:9.
        - ``count``: số video cần tạo (mặc định 1).

        ``recaptcha_token`` là chuỗi token hoặc ``Future[str]`` do
        ``FlowExtensionWebSocketService.request_captcha_token()`` trả về. Base URL,
        path endpoint và host asset được phép lấy từ ``data/google_flow_api.json``
        (``api_config.py``); session ID, XSRF token và cookie lấy từ constructor
        hoặc lần lượt từ ``FLOW_SESSION_ID``, ``FLOW_XSRF_TOKEN`` và ``FLOW_COOKIE``.
        Khi truyền Future, hãy gọi method blocking này từ worker thread, không gọi
        trên thread UI Qt.

        Dạng response, mapping model và path URL asset đã ký được ghi trong
        ``research/duong.txt``.
        """
        if isinstance(recaptcha_token, Future):
            self._event("chờ token reCAPTCHA từ extension")
            started = time.monotonic()
            try:
                recaptcha_token = recaptcha_token.result(timeout=self.timeout + 35.0)
            except Exception as error:
                self._event(f"không lấy được token sau {_ms(started)}ms: {error!r}")
                raise
            self._event(f"nhận token sau {_ms(started)}ms ({len(recaptcha_token)} ký tự)")
        self._update_auth_from_provider(auth_provider)
        if not recaptcha_token.strip():
            raise ValueError("recaptcha_token không được rỗng")

        payload = make_video_payload(
            prompt=request.prompt,
            project_id=request.project_id,
            recaptcha_token=recaptcha_token,
            model_key=request.model_key,
            aspect_ratio=request.aspect_ratio,
            count=request.count,
        )
        self._event(
            f"gửi {RPC_ID_CREATE_VIDEO}: project={request.project_id} model={request.model_key} "
            f"aspect={request.aspect_ratio} count={request.count} prompt={len(request.prompt)} ký tự"
        )
        rpc_result = self._call_rpc(RPC_ID_CREATE_VIDEO, request.project_id, payload)
        result = json.loads(rpc_result)
        if not isinstance(result, list) or len(result) < 4 or not isinstance(result[3], list):
            self._event(f"{RPC_ID_CREATE_VIDEO}: response shape lạ · {_snippet(rpc_result)}")
            raise ValueError("Kết quả YhhmEf có dạng không như mong đợi")

        # result[3] mỗi mục: [taskId, projectId, mediaId, ...] (xác nhận từ response thật của
        # Flow web, 2026-10). taskId ở [0], mediaId ở [2].
        task_ids: list[str] = []
        media_ids: list[str] = []
        for item in result[3]:
            if not isinstance(item, list) or len(item) < 3:
                continue
            task_id, media_id = item[0], item[2]
            if isinstance(media_id, str) and isinstance(task_id, str):
                media_ids.append(media_id)
                task_ids.append(task_id)
        if not media_ids:
            raise ValueError("Kết quả YhhmEf không có media ID nào")
        credits_left = result[1] if type(result[1]) is int else None
        self._event(f"{RPC_ID_CREATE_VIDEO}: mediaId={list(media_ids)} taskId={list(task_ids)} còn {credits_left} credit")
        return VideoGenerationResult(tuple(task_ids), tuple(media_ids), credits_left)

    def create_video_from_extension(
        self,
        request: VideoGenerationRequest,
        token_provider: CaptchaTokenProvider,
        *,
        action: str = "VIDEO_GENERATION",
        token_timeout: float = 30.0,
    ) -> Future[VideoGenerationResult]:
        """Lấy reCAPTCHA qua WebSocket client , rồi gọi API .

        Truyền ``VideoGenerationRequest`` gồm prompt, project ID, model key,
        aspect ratio (1=9:16, 2=16:9) và count (tùy chọn). ``token_provider``
        thường là ``FlowExtensionWebSocketService``. Method gửi ``captcha_request``
        và chờ ``captcha_response`` có ID tương ứng, sau đó truyền token nhận được
        vào ``create_video``. ``action`` và ``token_timeout`` được gửi tới extension;
        cấu hình API/session lấy từ constructor/biến môi trường của workflow này.
        Future trả về sẽ resolve thành task/media ID hoặc chuyển tiếp lỗi token/API
        mà không chặn thread UI của bên gọi.
        """
        token_future = token_provider.request_captcha_token(action, token_timeout)
        executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="video-create")
        result_future = executor.submit(self.create_video, request, token_future, token_provider)
        result_future.add_done_callback(lambda _result: executor.shutdown(wait=False))
        return result_future

    def check_progress(
        self,
        project_id: str,
        media_ids: tuple[str, ...],
    ) -> tuple[VideoProgress, ...]:
        """Poll trạng thái media từ API ;"""
        if not project_id.strip():
            raise ValueError("project_id không được rỗng")
        payload = make_progress_payload(media_ids)
        result = json.loads(self._call_rpc(RPC_ID_MEDIA_STATUS, project_id, payload))
        progress: list[VideoProgress] = []
        for media_id in media_ids:
            row = self._find_media_row(result, media_id)
            status_code = self._status_code(row)
            if status_code is None:
                status = "unknown"
            elif status_code in COMPLETED_STATUS_CODES:
                status = "completed"
            elif status_code in PROCESSING_STATUS_CODES:
                status = "processing"
            else:
                status = "failed"
            progress.append(VideoProgress(media_id=media_id, status=status, raw=row, status_code=status_code))
        return tuple(progress)

    @classmethod
    def _status_code(cls, row: object) -> int | None:
        """Mã trạng thái ở row[5][8][0]; không đúng vị trí thì dò mã 2/3 duy nhất trong row."""
        try:
            value = row[5][8][0]  # type: ignore[index]
        except (TypeError, IndexError, KeyError):
            value = None
        if type(value) is int:
            return value
        return cls._find_unambiguous_status_code(row)

    @classmethod
    def _find_media_row(cls, value: object, media_id: str) -> object | None:
        if isinstance(value, list):
            if len(value) >= 4 and value[0] == media_id:
                return value
            for item in value:
                row = cls._find_media_row(item, media_id)
                if row is not None:
                    return row
        return None

    @staticmethod
    def _find_unambiguous_status_code(value: object) -> int | None:
        codes: set[int] = set()
        pending = [value]
        while pending:
            current = pending.pop()
            if not isinstance(current, list):
                continue
            if len(current) == 1 and type(current[0]) is int and current[0] in (2, 3):
                codes.add(current[0])
            pending.extend(current)
        return next(iter(codes)) if len(codes) == 1 else None

    def get_preview(self, project_id: str, media_id: str) -> VideoPreview:
        """Đọc URL preview/download từ response media-details của API người dùng."""
        if not project_id.strip() or not media_id.strip():
            raise ValueError("project_id và media_id không được rỗng")
        details = json.loads(self._call_rpc(RPC_ID_MEDIA_DETAILS, project_id, [media_id]))
        if (
            not isinstance(details, list)
            or len(details) < 8
            or details[0] != media_id
            or details[1] != project_id
        ):
            raise ValueError("Kết quả as29s có media ID, project ID hoặc dạng không như mong đợi")
        preview_url = self._detail_url(details, (5, 10), "preview")
        download_url = self._detail_url(details, (7, 0, 8), "download")
        return VideoPreview(
            media_id=media_id,
            preview_url=preview_url,
            download_url=download_url,
        )

    def download_video(self, project_id: str, media_id: str, destination: Path) -> Path:
        """Tải URL asset đã ký do API người dùng trả về; không xin token."""
        preview = self.get_preview(project_id, media_id)
        if not preview.download_url:
            raise ValueError("Kết quả as29s không có URL tải video")
        url = self._validate_asset_url(preview.download_url)
        parts = urlsplit(url)
        self._event(f"tải {media_id} từ {parts.hostname}{parts.path}")
        started = time.monotonic()
        destination = Path(destination)
        destination.parent.mkdir(parents=True, exist_ok=True)
        partial_path = destination.with_name(destination.name + ".part")
        request = UrlRequest(url, headers={"User-Agent": "FlowRpcDemo/1.0"})
        opener = build_opener(_AllowedAssetRedirect(self.asset_allowed_hosts))
        try:
            with opener.open(request, timeout=self.timeout) as response, partial_path.open("wb") as output:
                final_url = self._validate_asset_url(response.geturl())
                if final_url != url:
                    self._validate_asset_url(final_url)
                while chunk := response.read(1024 * 1024):
                    output.write(chunk)
            partial_path.replace(destination)
        except (HTTPError, URLError, TimeoutError, OSError) as error:
            partial_path.unlink(missing_ok=True)
            self._event(f"tải {media_id} lỗi sau {_ms(started)}ms: {error!r}")
            raise
        self._event(f"tải {media_id} xong sau {_ms(started)}ms · {destination.stat().st_size} byte")
        return destination

    @staticmethod
    def _detail_url(details: list[object], path: tuple[int, ...], field: str) -> str:
        value: object = details
        for index in path:
            if not isinstance(value, list) or index >= len(value):
                raise ValueError(f"Kết quả as29s thiếu URL {field} tại {path}")
            value = value[index]
        if not isinstance(value, str) or not value:
            raise ValueError(f"Kết quả as29s không có URL {field}")
        return value

    def _validate_asset_url(self, url: str) -> str:
        parts = urlsplit(url)
        if (
            parts.scheme != "https"
            or not parts.hostname
            or parts.hostname.lower() not in self.asset_allowed_hosts
            or parts.username is not None
            or parts.password is not None
        ):
            raise ValueError("URL asset phải dùng HTTPS và thuộc host được cho phép")
        return url

    def handle_extension_message(self, message: object) -> None:
        """Điểm vào cho các mẫu message của extension; định nghĩa routing sau khi đã rà soát schema message."""
        raise NotImplementedError("Chưa triển khai routing message của extension.")


def _request_debug_summary(request: UrlRequest) -> str:
    query = parse_qs(urlsplit(request.full_url).query)
    body = request.data.decode("utf-8", errors="replace") if request.data else ""
    form = parse_qs(body)
    f_req = form.get("f.req", [""])[0]
    at = form.get("at", [""])[0]
    cookie = request.get_header("Cookie", "") or ""
    cookie_names = _cookie_names(cookie)
    core = {
        "1PSID": "__Secure-1PSID" in cookie_names,
        "1PSIDTS": "__Secure-1PSIDTS" in cookie_names,
        "3PSID": "__Secure-3PSID" in cookie_names,
        "3PSIDTS": "__Secure-3PSIDTS" in cookie_names,
        "SSID": "SSID" in cookie_names,
        "SAPISID": "SAPISID" in cookie_names,
        "1PAPISID": "__Secure-1PAPISID" in cookie_names,
        "3PAPISID": "__Secure-3PAPISID" in cookie_names,
        "NID": "NID" in cookie_names,
    }
    f_req_hash = hashlib.sha256(f_req.encode("utf-8")).hexdigest()[:12] if f_req else "-"
    return (
        f"rpcids={_one(query, 'rpcids')} source={_one(query, 'source-path')} "
        f"bl={_one(query, 'bl')} reqid={_one(query, '_reqid')} rt={_one(query, 'rt')} "
        f"sid_len={len(_one(query, 'f.sid'))} at_len={len(at)} "
        f"f_req_len={len(f_req)} f_req_sha12={f_req_hash} body_len={len(body)} "
        f"cookie_len={len(cookie)} cookie_count={len(cookie_names)} cookie_core={core} "
        f"cookie_names={sorted(cookie_names)} "
        f"origin={bool(request.get_header('Origin'))} referer={bool(request.get_header('Referer'))} "
        f"x_origin={bool(request.get_header('X-origin') or request.get_header('X-Origin'))} "
        f"x_same_domain={request.get_header('X-same-domain') or request.get_header('X-Same-Domain') or '-'} "
        f"authorization={_authorization_schemes(request)} "
        f"ua_len={len(request.get_header('User-agent') or request.get_header('User-Agent') or '')}"
    )


def _authorization_schemes(request: UrlRequest) -> str:
    """Chỉ trả tên scheme trong header Authorization (không lộ hash/chữ ký)."""
    value = request.get_header("Authorization") or request.get_header("authorization") or ""
    if not value:
        return "-"
    schemes = [token for token in value.split() if "_" not in token]
    return "+".join(schemes) if schemes else "set"


def _one(values: dict[str, list[str]], key: str) -> str:
    items = values.get(key) or []
    return items[0] if items else ""


def _cookie_names(cookie: str) -> set[str]:
    names: set[str] = set()
    for part in cookie.split(";"):
        name = part.strip().split("=", 1)[0].strip()
        if name:
            names.add(name)
    return names


def _text(value: object) -> str:
    return value.strip() if isinstance(value, str) else ""


def _ms(started: float) -> int:
    return int((time.monotonic() - started) * 1000)


def _snippet(text: str, limit: int = 300) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[:limit] + "…"


def _read_error_body(error: HTTPError) -> str:
    try:
        return _snippet(error.read().decode("utf-8", errors="replace"))
    except Exception:  # noqa: BLE001
        return ""


def _flow_error_code(response_text: str) -> str:
    """Trích mã lỗi Flow dạng PUBLIC_ERROR_* từ response batchexecute (HTTP 200 nhưng lỗi)."""
    marker = "PUBLIC_ERROR_"
    i = response_text.find(marker)
    if i == -1:
        return ""
    j = i + len(marker)
    while j < len(response_text) and (response_text[j].isalnum() or response_text[j] == "_"):
        j += 1
    return response_text[i:j]


def _flow_error_message(code: str) -> str:
    if code == "PUBLIC_ERROR_UNUSUAL_ACTIVITY":
        return (
            "Google chặn yêu cầu tạo video vì nghi hoạt động tự động "
            "(reCAPTCHA: PUBLIC_ERROR_UNUSUAL_ACTIVITY). Token reCAPTCHA do extension sinh "
            "không được chấp nhận cho YhhmEf. Cần tạo video qua thao tác UI thật trên Flow."
        )
    return f"Flow từ chối yêu cầu ({code})."
