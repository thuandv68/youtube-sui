"""WebSocket tối giản thuần Python (RFC 6455) cho nghiên cứu localhost.

Chỉ đủ dùng cho loopback, khung text nhỏ: handshake, gửi/nhận text/close/ping/pong,
unmask khung từ client, mask khung từ client-tới-server. KHÔNG hỗ trợ phân mảnh,
KHÔNG dùng cho production.
"""

from __future__ import annotations

import base64
import hashlib
import os
import socket
import struct
import threading
from typing import Callable

_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


def _accept_key(client_key: str) -> str:
    digest = hashlib.sha1((client_key + _GUID).encode("ascii")).digest()
    return base64.b64encode(digest).decode("ascii")


def _read_line(sock: socket.socket) -> bytes:
    data = b""
    while not data.endswith(b"\r\n"):
        chunk = sock.recv(1)
        if not chunk:
            break
        data += chunk
    return data


def _read_http_headers(sock: socket.socket) -> dict[str, str]:
    headers: dict[str, str] = {}
    _read_line(sock)  # request line
    while True:
        line = _read_line(sock)
        if line in (b"\r\n", b""):
            break
        if b":" in line:
            key, _, value = line.decode("latin-1").partition(":")
            headers[key.strip().lower()] = value.strip()
    return headers


def _recv_exact(sock: socket.socket, n: int) -> bytes:
    buf = b""
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise ConnectionError("socket đóng khi đang đọc")
        buf += chunk
    return buf


class WSConn:
    """Một kết nối WebSocket đã bắt tay xong."""

    def __init__(self, sock: socket.socket, is_server: bool) -> None:
        self.sock = sock
        self.is_server = is_server
        self._closed = False
        self._lock = threading.Lock()

    def send_text(self, text: str) -> None:
        self._send_frame(0x1, text.encode("utf-8"))

    def _send_frame(self, opcode: int, payload: bytes) -> None:
        # Server->client: không mask. Client->server: mask (bit + khóa 4 byte).
        mask = not self.is_server
        header = bytearray([0x80 | opcode])
        length = len(payload)
        mask_bit = 0x80 if mask else 0x00
        if length < 126:
            header.append(mask_bit | length)
        elif length < 65536:
            header.append(mask_bit | 126)
            header += struct.pack(">H", length)
        else:
            header.append(mask_bit | 127)
            header += struct.pack(">Q", length)
        if mask:
            key = os.urandom(4)
            header += key
            payload = bytes(b ^ key[i % 4] for i, b in enumerate(payload))
        with self._lock:
            if not self._closed:
                self.sock.sendall(bytes(header) + payload)

    def recv_text(self) -> str | None:
        """Trả về text; None khi đối phương đóng kết nối."""
        while True:
            try:
                first = _recv_exact(self.sock, 2)
            except (ConnectionError, OSError):
                return None
            opcode = first[0] & 0x0F
            masked = bool(first[1] & 0x80)
            length = first[1] & 0x7F
            try:
                if length == 126:
                    length = struct.unpack(">H", _recv_exact(self.sock, 2))[0]
                elif length == 127:
                    length = struct.unpack(">Q", _recv_exact(self.sock, 8))[0]
                key = _recv_exact(self.sock, 4) if masked else b""
                payload = _recv_exact(self.sock, length)
            except (ConnectionError, OSError):
                return None
            if masked:
                payload = bytes(b ^ key[i % 4] for i, b in enumerate(payload))
            if opcode == 0x8:  # close
                self.close()
                return None
            if opcode == 0x9:  # ping -> pong
                self._send_frame(0xA, payload)
                continue
            if opcode == 0xA:  # pong
                continue
            if opcode == 0x1:  # text
                return payload.decode("utf-8", errors="replace")
            # opcode khác (binary/continuation): bỏ qua trong nghiên cứu này
            return payload.decode("utf-8", errors="replace")

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            try:
                self.sock.sendall(bytes([0x88, 0x00]))
            except OSError:
                pass
            try:
                self.sock.close()
            except OSError:
                pass


class WSServer:
    """Server WS loopback, mỗi kết nối một thread gọi handler(conn)."""

    def __init__(self, host: str, port: int, handler: Callable[[WSConn], None]) -> None:
        self.host = host
        self.port = port
        self.handler = handler
        self._sock: socket.socket | None = None
        self._thread: threading.Thread | None = None
        self._running = False

    def start(self) -> int:
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._sock.bind((self.host, self.port))
        self._sock.listen(8)
        self.port = self._sock.getsockname()[1]
        self._running = True
        self._thread = threading.Thread(target=self._accept_loop, daemon=True)
        self._thread.start()
        return self.port

    def _accept_loop(self) -> None:
        while self._running:
            try:
                client, _ = self._sock.accept()
            except OSError:
                return
            threading.Thread(target=self._serve, args=(client,), daemon=True).start()

    def _serve(self, client: socket.socket) -> None:
        try:
            headers = _read_http_headers(client)
            key = headers.get("sec-websocket-key")
            if not key:
                client.close()
                return
            resp = (
                "HTTP/1.1 101 Switching Protocols\r\n"
                "Upgrade: websocket\r\n"
                "Connection: Upgrade\r\n"
                f"Sec-WebSocket-Accept: {_accept_key(key)}\r\n\r\n"
            )
            client.sendall(resp.encode("ascii"))
        except OSError:
            client.close()
            return
        conn = WSConn(client, is_server=True)
        try:
            self.handler(conn)
        finally:
            conn.close()

    def stop(self) -> None:
        self._running = False
        if self._sock:
            try:
                self._sock.close()
            except OSError:
                pass


def ws_connect(host: str, port: int, timeout: float = 5.0) -> WSConn:
    """Client WS: bắt tay rồi trả WSConn (mask khung gửi đi)."""
    sock = socket.create_connection((host, port), timeout=timeout)
    sock.settimeout(timeout)
    key = base64.b64encode(os.urandom(16)).decode("ascii")
    req = (
        f"GET / HTTP/1.1\r\nHost: {host}:{port}\r\n"
        "Upgrade: websocket\r\nConnection: Upgrade\r\n"
        f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n"
    )
    sock.sendall(req.encode("ascii"))
    headers = _read_http_headers(sock)
    if headers.get("sec-websocket-accept") != _accept_key(key):
        sock.close()
        raise ConnectionError("Bắt tay WebSocket thất bại")
    return WSConn(sock, is_server=False)
