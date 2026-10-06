"""Kênh WebSocket loopback nhận message từ extension Google Flow."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from threading import RLock
from uuid import uuid4

from websockets.asyncio.server import Server, ServerConnection, serve
from websockets.exceptions import ConnectionClosed

# Giới hạn thời gian tắt: service worker MV3 đang ngủ có thể không bao giờ trả lời close frame.
CLOSE_TIMEOUT = 1.0
# Instance app trước vừa bị kill có thể còn giữ port một lúc sau khi thoát.
BIND_RETRY_SECONDS = 15.0
BIND_RETRY_INTERVAL = 0.5


class FlowExtensionWebSocketServer:
    def __init__(self, host: str = "127.0.0.1", port: int = 17773) -> None:
        self.host = host
        self.port = port
        self._connection: ServerConnection | None = None
        self._on_message: Callable[[object], None] = lambda _message: None
        self._on_connection_changed: Callable[[bool], None] = lambda _connected: None
        self._pending_ping: asyncio.Future[None] | None = None
        self._pending_captcha: dict[str, asyncio.Future[str]] = {}
        self._auth_snapshot: dict[str, str] = {}
        self._auth_lock = RLock()
        self._ping_lock = asyncio.Lock()
        self._server: Server | None = None
        self._stop_event: asyncio.Event | None = None
        self._stop_requested = False

    async def serve_forever(
        self,
        on_message: Callable[[object], None] | None = None,
        on_started: Callable[[], None] | None = None,
        on_connection_changed: Callable[[bool], None] | None = None,
    ) -> None:
        self._on_message = on_message or (lambda _message: None)
        self._on_connection_changed = on_connection_changed or (lambda _connected: None)
        self._stop_event = asyncio.Event()
        self._server = await self._serve_with_retry()
        if self._server is None:
            return
        try:
            if on_started is not None:
                on_started()
            if self._stop_requested:
                self._stop_event.set()
            await self._stop_event.wait()
        finally:
            server = self._server
            if server is not None:
                server.close(close_connections=True)
                try:
                    # Có giới hạn thời gian: nếu task này bị cancel trước khi tới đây, task close
                    # của websockets cũng có thể bị cancel và wait_closed() sẽ không bao giờ trả về.
                    await asyncio.wait_for(server.wait_closed(), timeout=CLOSE_TIMEOUT + 1.0)
                except TimeoutError:
                    pass
                finally:
                    self.abort_connections()
                    self._server = None

    async def _serve_with_retry(self) -> Server | None:
        """Bind port, thử lại trong lúc instance trước vẫn chưa nhả port."""
        loop = asyncio.get_running_loop()
        deadline = loop.time() + BIND_RETRY_SECONDS
        while not self._stop_requested:
            try:
                return await serve(
                    self._handle_connection, self.host, self.port, close_timeout=CLOSE_TIMEOUT
                )
            except OSError:
                if loop.time() >= deadline:
                    raise
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=BIND_RETRY_INTERVAL)
            except TimeoutError:
                pass
        return None

    def request_stop(self) -> None:
        """Yêu cầu serve_forever() đóng listener và các kết nối; gọi trên thread của loop."""
        self._stop_requested = True
        if self._stop_event is not None:
            self._stop_event.set()

    def abort_connections(self) -> None:
        """Ngắt ngay mọi kết nối TCP để extension nhận ra và kết nối lại."""
        server = self._server
        connections = set(server.connections) if server is not None else set()
        if self._connection is not None:
            connections.add(self._connection)
        for connection in connections:
            connection.transport.abort()

    async def ping(self, timeout: float = 5.0) -> bool:
        """Gửi ping tầng ứng dụng của extension và chờ pong."""
        async with self._ping_lock:
            connection = self._connection
            if connection is None:
                return False

            waiter = asyncio.get_running_loop().create_future()
            self._pending_ping = waiter
            try:
                await connection.send(json.dumps({"type": "ping"}))
                await asyncio.wait_for(waiter, timeout=timeout)
                return True
            except (ConnectionClosed, ConnectionError, TimeoutError):
                return False
            finally:
                if self._pending_ping is waiter:
                    self._pending_ping = None

    def auth_snapshot(self) -> dict[str, str]:
        """Trả bản sao auth mới nhất extension gửi xuống; không log/biến đổi giá trị."""
        with self._auth_lock:
            return dict(self._auth_snapshot)

    def _update_auth_snapshot(self, message: object) -> None:
        if not isinstance(message, dict):
            return
        auth = message.get("auth")
        if not isinstance(auth, dict):
            auth = message if message.get("type") == "auth" else {}
        session_id = _text(auth.get("session_id") or auth.get("f.sid") or auth.get("sid"))
        xsrf_token = _text(auth.get("xsrf_token") or auth.get("at") or auth.get("xsrf"))
        cookie = _cookie_text(auth.get("cookie") or auth.get("cookies") or auth.get("cookie_header"))
        if not (session_id or xsrf_token or cookie):
            return
        with self._auth_lock:
            if session_id:
                self._auth_snapshot["session_id"] = session_id
            if xsrf_token:
                self._auth_snapshot["xsrf_token"] = xsrf_token
            if cookie:
                self._auth_snapshot["cookie"] = cookie

    async def request_captcha_token(
        self,
        action: str = "IMAGE_GENERATION",
        timeout: float = 30.0,
    ) -> str:
        """Xin token từ extension đang kết nối và ghép response theo id."""
        if not action.strip():
            raise ValueError("action không được rỗng")
        if timeout <= 0:
            raise ValueError("timeout phải lớn hơn 0")
        connection = self._connection
        if connection is None:
            raise ConnectionError("Chưa có extension nào kết nối WebSocket")

        request_id = uuid4().hex
        waiter = asyncio.get_running_loop().create_future()
        self._pending_captcha[request_id] = waiter
        message = {
            "type": "captcha_request",
            "id": request_id,
            "action": action,
            "timeoutMs": round(timeout * 1000),
        }
        try:
            await connection.send(json.dumps(message))
            return await asyncio.wait_for(waiter, timeout=timeout + 5.0)
        finally:
            self._pending_captcha.pop(request_id, None)

    def _handle_captcha_response(self, message: dict[str, object]) -> None:
        request_id = message.get("id")
        if not isinstance(request_id, str):
            return
        waiter = self._pending_captcha.get(request_id)
        if waiter is None or waiter.done():
            return
        error = message.get("error")
        if error is not None:
            waiter.set_exception(RuntimeError(str(error)))
            return
        token = message.get("token")
        if isinstance(token, str) and token:
            waiter.set_result(token)
        else:
            waiter.set_exception(ValueError("captcha_response không có token hoặc error"))

    def _fail_pending_captcha(self, message: str) -> None:
        for waiter in self._pending_captcha.values():
            if not waiter.done():
                waiter.set_exception(ConnectionError(message))
        self._pending_captcha.clear()

    async def _handle_connection(self, connection: ServerConnection) -> None:
        previous = self._connection
        if previous is not None and previous is not connection:
            await previous.close()
            self._fail_pending_captcha("Kết nối WebSocket của extension đã bị thay thế")
        self._connection = connection
        self._on_connection_changed(True)
        try:
            async for message in connection:
                if isinstance(message, bytes):
                    message = message.decode("utf-8", errors="replace")
                try:
                    data = json.loads(message)
                except json.JSONDecodeError:
                    data = message

                self._update_auth_snapshot(data)
                if isinstance(data, dict) and data.get("type") == "pong":
                    waiter = self._pending_ping
                    if waiter is not None and not waiter.done():
                        waiter.set_result(None)
                elif isinstance(data, dict) and data.get("type") == "captcha_response":
                    self._handle_captcha_response(data)
                else:
                    self._on_message(data)
        except ConnectionClosed:
            pass
        finally:
            if self._connection is connection:
                self._connection = None
                self._on_connection_changed(False)
            waiter = self._pending_ping
            if waiter is not None and not waiter.done():
                waiter.set_exception(ConnectionError("Extension đã mất kết nối WebSocket"))
            if self._connection is None:
                self._fail_pending_captcha("Extension đã mất kết nối WebSocket")


async def serve_extension_messages(
    on_message: Callable[[object], None],
    host: str = "127.0.0.1",
    port: int = 17773,
    on_started: Callable[[], None] | None = None,
    on_connection_changed: Callable[[bool], None] | None = None,
) -> None:
    server = FlowExtensionWebSocketServer(host, port)
    await server.serve_forever(on_message, on_started, on_connection_changed)


def _text(value: object) -> str:
    return value.strip() if isinstance(value, str) else ""


def _cookie_text(value: object) -> str:
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, dict):
        pairs = []
        for key, item in value.items():
            name = str(key).strip()
            text = str(item).strip()
            if name and text:
                pairs.append(f"{name}={text}")
        return "; ".join(pairs)
    if isinstance(value, list):
        return "; ".join(str(item).strip() for item in value if str(item).strip())
    return ""
