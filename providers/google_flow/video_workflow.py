"""Client workflow video cho API service của chính người dùng.

Client này không gọi endpoint Google Flow. Các request dạng RPC của nó gửi tới
base URL do người dùng cấu hình, nơi triển khai contract đã ghi trong research.
"""

from __future__ import annotations

import json
import os
from concurrent.futures import Future
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request as UrlRequest, build_opener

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

DEFAULT_API_BASE_URL = "http://localhost:8080/"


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


@dataclass(frozen=True)
class VideoProgress:
    media_id: str
    status: str
    raw: object = None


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
    """Gọi API video của người dùng và các URL media đã ký của API đó."""

    def __init__(
        self,
        base_url: str | None = None,
        session_id: str | None = None,
        xsrf_token: str | None = None,
        cookie: str | None = None,
        timeout: float = 20.0,
        asset_allowed_hosts: tuple[str, ...] | None = None,
    ) -> None:
        self.base_url = (
            base_url or os.environ.get("FLOW_API_BASE_URL", DEFAULT_API_BASE_URL)
        ).rstrip("/")
        self.session_id = session_id or os.environ.get("FLOW_SESSION_ID", "")
        self.xsrf_token = xsrf_token or os.environ.get("FLOW_XSRF_TOKEN", "")
        self.cookie = cookie or os.environ.get("FLOW_COOKIE", "")
        self.timeout = timeout
        configured_hosts = asset_allowed_hosts or tuple(
            host.strip().lower()
            for host in os.environ.get("FLOW_ASSET_ALLOWED_HOSTS", "flow-content.google").split(",")
            if host.strip()
        )
        self.asset_allowed_hosts = frozenset(configured_hosts)

    def create_video(
        self,
        request: VideoGenerationRequest,
        recaptcha_token: str | Future[str],
    ) -> VideoGenerationResult:
        """Tạo video qua API của người dùng đã cấu hình.

        Luồng: chờ token được truyền trực tiếp hoặc lấy qua trao đổi WebSocket
        ``captcha_request``/``captcha_response`` với extension của người dùng, dựng
        payload tương thích YhhmEf, POST tới ``base_url`` rồi parse task/media ID.
        Method này không gửi request nào tới endpoint API của Google Flow.

        ``request`` phải có:
        - ``prompt``: nội dung prompt, không rỗng.
        - ``project_id``: ID project đích; cũng dùng trong source path của request.
        - ``model_key``: key cấu hình model, ví dụ ``abra_t2v_6s_360p``.
        - ``aspect_ratio``: ``1`` cho 9:16 hoặc ``2`` cho 16:9.
        - ``count``: số video cần tạo (mặc định 1).

        ``recaptcha_token`` là chuỗi token hoặc ``Future[str]`` do
        ``FlowExtensionWebSocketService.request_captcha_token()`` trả về. Base URL
        của API, session ID, XSRF token và cookie lấy từ constructor của client này
        hoặc lần lượt từ ``FLOW_API_BASE_URL``, ``FLOW_SESSION_ID``,
        ``FLOW_XSRF_TOKEN`` và ``FLOW_COOKIE``. Khi truyền Future, hãy gọi method
        blocking này từ worker thread, không gọi trên thread UI Qt.

        Dạng response, mapping model và path URL asset đã ký được ghi trong
        ``research/duong.txt``. ``FLOW_ASSET_ALLOWED_HOSTS`` cấu hình chính xác các
        host HTTPS được chấp nhận cho URL preview/download.
        """
        if isinstance(recaptcha_token, Future):
            recaptcha_token = recaptcha_token.result(timeout=self.timeout + 35.0)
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
        http_request = make_request(
            base_url=self.base_url,
            project_id=request.project_id,
            session_id=self.session_id,
            xsrf_token=self.xsrf_token,
            rpc_id=RPC_ID_CREATE_VIDEO,
            payload=payload,
            cookie=self.cookie,
        )
        response_text = send_request(http_request, timeout=self.timeout)
        response = parse_response(response_text)
        rpc_result = find_rpc_result(response, RPC_ID_CREATE_VIDEO)
        if rpc_result is None:
            raise ValueError("Response API không có kết quả YhhmEf")

        result = json.loads(rpc_result)
        if not isinstance(result, list) or len(result) < 4 or not isinstance(result[3], list):
            raise ValueError("Kết quả YhhmEf có dạng không như mong đợi")

        task_ids: list[str] = []
        media_ids: list[str] = []
        for item in result[3]:
            if not isinstance(item, list) or len(item) < 3:
                continue
            media_id, task_id = item[0], item[2]
            if isinstance(media_id, str) and isinstance(task_id, str):
                media_ids.append(media_id)
                task_ids.append(task_id)
        if not media_ids:
            raise ValueError("Kết quả YhhmEf không có media ID nào")
        return VideoGenerationResult(tuple(task_ids), tuple(media_ids))

    def create_video_from_extension(
        self,
        request: VideoGenerationRequest,
        token_provider: CaptchaTokenProvider,
        *,
        action: str = "IMAGE_GENERATION",
        token_timeout: float = 30.0,
    ) -> Future[VideoGenerationResult]:
        """Lấy reCAPTCHA qua WebSocket client của người dùng, rồi gọi API của người dùng.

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
        result_future = executor.submit(self.create_video, request, token_future)
        result_future.add_done_callback(lambda _result: executor.shutdown(wait=False))
        return result_future

    def check_progress(
        self,
        project_id: str,
        media_ids: tuple[str, ...],
    ) -> tuple[VideoProgress, ...]:
        """Poll trạng thái media từ API của người dùng; thao tác này không xin token."""
        if not project_id.strip():
            raise ValueError("project_id không được rỗng")
        payload = make_progress_payload(media_ids)
        http_request = make_request(
            base_url=self.base_url,
            project_id=project_id,
            session_id=self.session_id,
            xsrf_token=self.xsrf_token,
            rpc_id=RPC_ID_MEDIA_STATUS,
            payload=payload,
            cookie=self.cookie,
        )
        response_text = send_request(http_request, timeout=self.timeout)
        response = parse_response(response_text)
        rpc_result = find_rpc_result(response, RPC_ID_MEDIA_STATUS)
        if rpc_result is None:
            raise ValueError("Response API không có kết quả jwpduf")
        result = json.loads(rpc_result)
        progress: list[VideoProgress] = []
        for media_id in media_ids:
            row = self._find_media_row(result, media_id)
            status_code = self._find_unambiguous_status_code(row)
            status = {2: "processing", 3: "completed"}.get(status_code, "unknown")
            progress.append(VideoProgress(media_id=media_id, status=status, raw=row))
        return tuple(progress)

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
        http_request = make_request(
            base_url=self.base_url,
            project_id=project_id,
            session_id=self.session_id,
            xsrf_token=self.xsrf_token,
            rpc_id=RPC_ID_MEDIA_DETAILS,
            payload=[media_id],
            cookie=self.cookie,
        )
        response_text = send_request(http_request, timeout=self.timeout)
        response = parse_response(response_text)
        rpc_result = find_rpc_result(response, RPC_ID_MEDIA_DETAILS)
        if rpc_result is None:
            raise ValueError("Response API không có kết quả as29s")
        details = json.loads(rpc_result)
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
        except (HTTPError, URLError, TimeoutError, OSError):
            partial_path.unlink(missing_ok=True)
            raise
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