"""Kênh HTTP gửi request batchexecute của Google Flow."""

from __future__ import annotations

from urllib.parse import urlencode
from urllib.request import Request, urlopen

from providers.google_flow.api_config import DEFAULT_BATCHEXECUTE_PATH
from providers.google_flow.rpc_protocol import FRONTEND_VERSION, encode_batchexecute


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
            "_reqid": "100000",
            "rt": "c",
        }
    )
    body = urlencode(
        {"f.req": encode_batchexecute(rpc_id, payload), "at": xsrf_token}
    ).encode("utf-8")
    url = f"{base_url.rstrip('/')}/{path.lstrip('/')}?{query}"
    return Request(
        url,
        data=body,
        headers={
            "Content-Type": "application/x-www-form-urlencoded;charset=UTF-8",
            "Cookie": cookie,
            "User-Agent": "FlowRpcDemo/1.0",
        },
        method="POST",
    )


def send_request(request: Request, timeout: float = 20) -> str:
    with urlopen(request, timeout=timeout) as response:
        return response.read().decode("utf-8", errors="replace")