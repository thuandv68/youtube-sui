"""Demo dry-run cho dạng RPC batchexecute của Google Flow đã ghi trong tài liệu."""

from __future__ import annotations

import asyncio
import argparse
import json
import os
import sys
from pathlib import Path
from urllib.error import HTTPError, URLError

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from providers.google_flow.extension_websocket import serve_extension_messages
from providers.google_flow.rpc_client import make_request, send_request
from providers.google_flow.rpc_protocol import (
    RPC_ID_CREATE_VIDEO,
    RPC_ID_CREDITS,
    find_rpc_result,
    make_video_payload,
    parse_response,
)


def print_extension_message(message: object) -> None:
    print(json.dumps(message, ensure_ascii=False, indent=2), flush=True)


def main() -> int:
    parser = argparse.ArgumentParser(description="Chạy thử (dry-run) hoặc gửi các request Flow RPC đã ghi trong tài liệu.")
    parser.add_argument("--listen-ws", action="store_true", help="Nhận message test qua WebSocket local.")
    parser.add_argument("--action", choices=("credits", "create"), default="credits")
    parser.add_argument(
        "--base-url",
        default=os.environ.get("FLOW_API_BASE_URL", "https://test.com"),
        help="Base URL của server test (mặc định: https://test.com)",
    )
    parser.add_argument("--project-id", default="demo-project")
    parser.add_argument("--prompt", default="A paper airplane gliding across a bright sky")
    parser.add_argument("--model-key", default="abra_t2v_6s_360p")
    parser.add_argument("--aspect-ratio", type=int, choices=(1, 2), default=1)
    parser.add_argument("--count", type=int, default=1)
    parser.add_argument(
        "--send", action="store_true", help="Gửi request thật; mặc định chỉ dry-run."
    )
    parser.add_argument(
        "--confirm-generation",
        action="store_true",
        help="Bắt buộc khi dùng --send --action create vì tạo video có thể tốn credit.",
    )
    args = parser.parse_args()

    if args.listen_ws:
        try:
            asyncio.run(
                serve_extension_messages(
                    print_extension_message,
                    on_started=lambda: print(
                        "WebSocket server đang lắng nghe tại ws://127.0.0.1:17773/", flush=True
                    ),
                )
            )
        except KeyboardInterrupt:
            print("WebSocket server đã dừng.")
        return 0

    if args.action == "create":
        rpc_id = RPC_ID_CREATE_VIDEO
        payload = make_video_payload(
            args.prompt,
            args.project_id,
            os.environ.get("FLOW_RECAPTCHA_TOKEN", "fake-recaptcha-token"),
            args.model_key,
            args.aspect_ratio,
            args.count,
        )
    else:
        rpc_id = RPC_ID_CREDITS
        payload = []

    if args.send and args.action == "create" and not args.confirm_generation:
        parser.error("--send --action create cần thêm --confirm-generation")

    request = make_request(
        args.base_url,
        args.project_id,
        os.environ.get("FLOW_SESSION_ID", "fake-session-id"),
        os.environ.get("FLOW_XSRF_TOKEN", "fake-xsrf-token"),
        rpc_id,
        payload,
        os.environ.get("FLOW_COOKIE", "SID=fake-session-cookie"),
    )

    if not args.send:
        print("Dry-run; không gửi request mạng nào.")
        print(f"POST {request.full_url}")
        print(f"Content-Type: {request.get_header('Content-type')}")
        print(f"Cookie: {request.get_header('Cookie')}")
        print(request.data.decode("utf-8"))
        return 0

    try:
        response_text = send_request(request, timeout=20)
    except (HTTPError, URLError, TimeoutError) as error:
        print(f"Request thất bại: {error}", file=sys.stderr)
        return 1

    try:
        parsed = parse_response(response_text)
    except json.JSONDecodeError:
        print(response_text)
        return 0

    rpc_result = find_rpc_result(parsed, rpc_id)
    print(rpc_result if rpc_result is not None else json.dumps(parsed, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())