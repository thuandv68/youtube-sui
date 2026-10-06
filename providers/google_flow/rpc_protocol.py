"""Payload batchexecute của Google Flow và phần parse response."""

from __future__ import annotations

import json
import uuid

RPC_ID_CREDITS = "nzlxg"
RPC_ID_CREATE_VIDEO = "YhhmEf"
RPC_ID_MEDIA_STATUS = "jwpduf"
RPC_ID_MEDIA_DETAILS = "as29s"
FRONTEND_VERSION = "boq_labs-ai-sandbox-frontend_20261002.00_p0"


def make_video_payload(
    prompt: str,
    project_id: str,
    recaptcha_token: str,
    model_key: str = "abra_t2v_6s_360p",
    aspect_ratio: int = 1,
    count: int = 1,
) -> list[object]:
    if not prompt.strip():
        raise ValueError("prompt không được rỗng")
    if aspect_ratio not in (1, 2):
        raise ValueError("aspect_ratio phải là 1 (9:16) hoặc 2 (16:9)")
    if count < 1:
        raise ValueError("count phải từ 1 trở lên")

    # Khớp đúng payload YhhmEf trình duyệt gửi (bắt được từ Flow web, 2026-10):
    # phần tử video chỉ gồm 5 trường (prompt, model, aspect, null, [,,,,UUID,UUID]),
    # KHÔNG kèm trường duration/mode cũ; phần tử cuối là [UUID, 1]. Payload lạ (thừa
    # trường hoặc sai cờ) khiến Flow trả PUBLIC_ERROR_UNUSUAL_ACTIVITY.
    videos = [
        [
            [None, None, [[[prompt]]]],
            model_key,
            aspect_ratio,
            None,
            [None, None, None, None, str(uuid.uuid4()).upper(), str(uuid.uuid4()).upper()],
        ]
        for _ in range(count)
    ]
    return [
        videos,
        [None, 22, None, None, None, project_id, None, None, None, None, [recaptcha_token, 1]],
        [str(uuid.uuid4()).upper(), 1],
    ]


def encode_batchexecute(rpc_id: str, payload: object) -> str:
    inner_payload = json.dumps(payload, separators=(",", ":"))
    return json.dumps(
        [[[rpc_id, inner_payload, None, "generic"]]], separators=(",", ":")
    )


def make_progress_payload(media_ids: tuple[str, ...]) -> list[object]:
    if not media_ids or any(not media_id.strip() for media_id in media_ids):
        raise ValueError("media_ids phải có ít nhất một id không rỗng")
    return [None, None, [[media_id] for media_id in media_ids]]


def parse_response(response_text: str) -> object:
    """Parse response batchexecute: JSON thường, hoặc dạng chunk của `rt=c` ("<độ dài>\n<JSON>" lặp lại)."""
    cleaned = response_text.lstrip()
    if cleaned.startswith(")]}'"):
        cleaned = cleaned[4:]
    cleaned = cleaned.strip()
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        pass
    decoder = json.JSONDecoder()
    chunks: list[object] = []
    index = 0
    while index < len(cleaned):
        if cleaned[index].isspace():
            index += 1
            continue
        value, index = decoder.raw_decode(cleaned, index)
        if type(value) is not int:  # dòng độ dài chunk
            chunks.append(value)
    return chunks


def find_rpc_result(value: object, rpc_id: str) -> str | None:
    if isinstance(value, list):
        if len(value) >= 3 and value[0] == "wrb.fr" and value[1] == rpc_id:
            return value[2] if isinstance(value[2], str) else json.dumps(value[2])
        for item in value:
            result = find_rpc_result(item, rpc_id)
            if result is not None:
                return result
    return None