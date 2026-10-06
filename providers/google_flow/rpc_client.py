"""Kênh HTTP gửi request batchexecute của Google Flow."""

from __future__ import annotations

from itertools import count
from time import time
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from providers.google_flow.api_config import DEFAULT_BATCHEXECUTE_PATH
from providers.google_flow.rpc_protocol import FRONTEND_VERSION, encode_batchexecute


_REQID_COUNTER = count((int(time() * 1000) % 9_000_000) + 100_000)


def make_request(
    base_url: str,
    project_id: str,
    session_id: str,
    xsrf_token: str,
    rpc_id: str,
    payload: object,
    cookie: str,
    path: str = DEFAULT_BATCHEXECUTE_PATH,
) -> Request:
    query = urlencode(
        {
            "rpcids": rpc_id,
            "source-path": f"/project/{project_id}",
            "bl": FRONTEND_VERSION,
            "f.sid": session_id,
            "hl": "vi",
            "_reqid": str(next(_REQID_COUNTER)),
            "rt": "c",
        }
    )
    body = urlencode(
        {"f.req": encode_batchexecute(rpc_id, payload), "at": xsrf_token}
    ).encode("utf-8")
    root_url = base_url.rstrip("/")
    url = f"{root_url}/{path.lstrip('/')}?{query}"
    # Đây là endpoint same-origin first-party: app web chỉ gửi Content-Type + X-Same-Domain,
    # còn Cookie/Origin/Referer do trình duyệt tự thêm. Xác thực bằng cookie + token `at`.
    # KHÔNG gửi Authorization (SAPISIDHASH) hay X-Origin — những header đó khiến server coi là
    # cross-origin và trả HTTP 401 (UNAUTHENTICATED).
    headers = {
        "Content-Type": "application/x-www-form-urlencoded;charset=UTF-8",
        "Cookie": cookie,
        "Origin": root_url,
        "Referer": f"{root_url}/project/{project_id}",
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/129.0.0.0 Safari/537.36",
        "X-Same-Domain": "1",
    }
    return Request(
        url,
        data=body,
        headers=headers,
        method="POST",
    )


def send_request(request: Request, timeout: float = 20) -> str:
    with urlopen(request, timeout=timeout) as response:
        return response.read().decode("utf-8", errors="replace")