"""Cầu nối HTTP proxy local, chuyển tiếp qua SOCKS5 upstream."""

from __future__ import annotations

import ipaddress
import select
import socket
import socketserver
import struct
import threading
from dataclasses import dataclass
from typing import ClassVar
from urllib.parse import urlsplit


@dataclass(frozen=True)
class UpstreamSocks5:
    """Thông tin SOCKS5 upstream."""

    host: str
    port: int
    username: str = ""
    password: str = ""


class LocalSocksBridge:
    """HTTP proxy local để Chromium/WebEngine đi qua SOCKS5 có auth ổn định hơn."""

    def __init__(self, upstream: UpstreamSocks5) -> None:
        self.upstream = upstream
        handler = _make_handler(upstream)
        self.server = _ThreadedProxyServer(("127.0.0.1", 0), handler)
        self.port = int(self.server.server_address[1])
        self._thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def start(self) -> None:
        """Chạy bridge ở background thread."""
        self._thread.start()

    def stop(self) -> None:
        """Dừng bridge."""
        self.server.shutdown()
        self.server.server_close()


class _ThreadedProxyServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


def _make_handler(upstream: UpstreamSocks5) -> type[socketserver.BaseRequestHandler]:
    class _ProxyHandler(socketserver.BaseRequestHandler):
        upstream_config: ClassVar[UpstreamSocks5] = upstream

        def handle(self) -> None:
            client: socket.socket = self.request
            client.settimeout(20)
            try:
                request_head = _read_http_head(client)
                if not request_head:
                    return
                first_line = request_head.split(b"\r\n", 1)[0].decode("iso-8859-1", errors="replace")
                method, target, version = _parse_request_line(first_line)
                if method.upper() == "CONNECT":
                    dest_host, dest_port = _parse_connect_target(target)
                    upstream_socket = _open_socks5_connection(self.upstream_config, dest_host, dest_port)
                    client.sendall(b"HTTP/1.1 200 Connection Established\r\n\r\n")
                    _relay(client, upstream_socket)
                    return

                dest_host, dest_port, rewritten_request = _rewrite_absolute_http_request(request_head, target)
                upstream_socket = _open_socks5_connection(self.upstream_config, dest_host, dest_port)
                upstream_socket.sendall(rewritten_request)
                _relay(client, upstream_socket)
            except Exception:
                try:
                    client.sendall(b"HTTP/1.1 502 Bad Gateway\r\nConnection: close\r\n\r\n")
                except OSError:
                    pass

    return _ProxyHandler


def _read_http_head(client: socket.socket) -> bytes:
    data = bytearray()
    while b"\r\n\r\n" not in data and len(data) <= 65536:
        chunk = client.recv(4096)
        if not chunk:
            break
        data.extend(chunk)
    return bytes(data)


def _parse_request_line(line: str) -> tuple[str, str, str]:
    parts = line.split()
    if len(parts) != 3:
        raise ValueError("dòng request proxy không hợp lệ")
    return parts[0], parts[1], parts[2]


def _parse_connect_target(target: str) -> tuple[str, int]:
    if target.startswith("["):
        host, _, tail = target[1:].partition("]")
        port_text = tail[1:] if tail.startswith(":") else "443"
    else:
        host, _, port_text = target.rpartition(":")
        if not host:
            host = target
            port_text = "443"
    return host, int(port_text or "443")


def _rewrite_absolute_http_request(request_head: bytes, target: str) -> tuple[str, int, bytes]:
    parsed = urlsplit(target)
    if not parsed.hostname:
        raise ValueError("chỉ hỗ trợ request HTTP proxy dạng absolute-form")
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    path = parsed.path or "/"
    if parsed.query:
        path = f"{path}?{parsed.query}"

    lines = request_head.split(b"\r\n")
    method, _target, version = _parse_request_line(lines[0].decode("iso-8859-1", errors="replace"))
    lines[0] = f"{method} {path} {version}".encode("iso-8859-1")
    return parsed.hostname, port, b"\r\n".join(lines)


def _open_socks5_connection(upstream: UpstreamSocks5, dest_host: str, dest_port: int) -> socket.socket:
    sock = socket.create_connection((upstream.host, upstream.port), timeout=20)
    sock.settimeout(20)
    try:
        methods = [0x00]
        if upstream.username:
            methods.append(0x02)
        sock.sendall(bytes([0x05, len(methods), *methods]))
        version, method = _recv_exact(sock, 2)
        if version != 0x05 or method == 0xFF:
            raise OSError("SOCKS5 upstream từ chối các phương thức xác thực")

        if method == 0x02:
            _socks5_username_password_auth(sock, upstream.username, upstream.password)
        elif method != 0x00:
            raise OSError("SOCKS5 upstream chọn phương thức xác thực không được hỗ trợ")

        address_payload = _build_socks5_address(dest_host)
        request = b"\x05\x01\x00" + address_payload + struct.pack("!H", int(dest_port))
        sock.sendall(request)
        _read_socks5_connect_response(sock)
        sock.settimeout(None)
        return sock
    except Exception:
        sock.close()
        raise


def _socks5_username_password_auth(sock: socket.socket, username: str, password: str) -> None:
    user = username.encode("utf-8")
    pwd = password.encode("utf-8")
    if len(user) > 255 or len(pwd) > 255:
        raise OSError("username/password SOCKS5 quá dài")
    sock.sendall(bytes([0x01, len(user)]) + user + bytes([len(pwd)]) + pwd)
    version, status = _recv_exact(sock, 2)
    if version != 0x01 or status != 0x00:
        raise OSError("xác thực username/password SOCKS5 thất bại")


def _build_socks5_address(host: str) -> bytes:
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        encoded_host = host.encode("idna")
        if len(encoded_host) > 255:
            raise OSError("domain SOCKS5 quá dài")
        return b"\x03" + bytes([len(encoded_host)]) + encoded_host

    if ip.version == 4:
        return b"\x01" + ip.packed
    return b"\x04" + ip.packed


def _read_socks5_connect_response(sock: socket.socket) -> None:
    version, reply_code, _reserved, address_type = _recv_exact(sock, 4)
    if version != 0x05 or reply_code != 0x00:
        raise OSError(f"SOCKS5 kết nối thất bại, mã lỗi {reply_code}")
    if address_type == 0x01:
        _recv_exact(sock, 4)
    elif address_type == 0x03:
        length = _recv_exact(sock, 1)[0]
        _recv_exact(sock, length)
    elif address_type == 0x04:
        _recv_exact(sock, 16)
    else:
        raise OSError("SOCKS5 upstream trả về loại địa chỉ không hợp lệ")
    _recv_exact(sock, 2)


def _recv_exact(sock: socket.socket, length: int) -> bytes:
    data = bytearray()
    while len(data) < length:
        chunk = sock.recv(length - len(data))
        if not chunk:
            raise OSError("socket bị đóng trong lúc đọc")
        data.extend(chunk)
    return bytes(data)


def _relay(left: socket.socket, right: socket.socket) -> None:
    sockets = [left, right]
    try:
        for sock in sockets:
            sock.setblocking(False)
        while True:
            readable, _, errored = select.select(sockets, [], sockets, 60)
            if errored:
                break
            if not readable:
                break
            for sock in readable:
                other = right if sock is left else left
                try:
                    data = sock.recv(65536)
                    if not data:
                        return
                    other.sendall(data)
                except OSError:
                    return
    finally:
        for sock in sockets:
            try:
                sock.close()
            except OSError:
                pass
