"""Đọc header MP4 để kiểm tra file video Flow trả về (thuần Python, không cần ffprobe)."""

from __future__ import annotations

from typing import Any, Iterator


def inspect_mp4(payload: bytes) -> dict[str, Any]:
    """Kiểm tra box cấp cao nhất và đọc kích thước/thời lượng/audio.

    ok = ftyp ở đầu file, có moov và mdat, các box khớp đúng độ dài file.
    """
    boxes: list[str] = []
    pos = 0
    size_ok = True
    while pos + 8 <= len(payload):
        size = int.from_bytes(payload[pos:pos + 4], "big")
        kind = payload[pos + 4:pos + 8].decode("latin-1")
        header = 8
        if size == 1 and pos + 16 <= len(payload):
            size = int.from_bytes(payload[pos + 8:pos + 16], "big")
            header = 16
        elif size == 0:
            size = len(payload) - pos
        if size < header or pos + size > len(payload):
            size_ok = False
            boxes.append(f"{kind}!")
            break
        boxes.append(kind)
        pos += size
    ok = bool(boxes) and boxes[0] == "ftyp" and "moov" in boxes and "mdat" in boxes and size_ok and pos == len(payload)
    info: dict[str, Any] = {"ok": ok, "boxes": boxes[:12]}
    if ok:
        try:
            info.update(_read_tracks(payload))
        except (ValueError, IndexError) as exc:
            info["track_error"] = str(exc)
    return info


def _iter_boxes(buf: bytes, start: int, end: int) -> Iterator[tuple[str, int, int]]:
    pos = start
    while pos + 8 <= end:
        size = int.from_bytes(buf[pos:pos + 4], "big")
        kind = buf[pos + 4:pos + 8].decode("latin-1")
        header = 8
        if size == 1:
            size = int.from_bytes(buf[pos + 8:pos + 16], "big")
            header = 16
        elif size == 0:
            size = end - pos
        if size < header:
            raise ValueError(f"box {kind} size {size} lỗi")
        yield kind, pos + header, pos + size
        pos += size


def _read_tracks(buf: bytes) -> dict[str, Any]:
    out: dict[str, Any] = {"duration": None, "width": None, "height": None, "has_audio": False}
    tracks: list[dict[str, Any]] = []
    for kind, body, end in _iter_boxes(buf, 0, len(buf)):
        if kind != "moov":
            continue
        for k2, b2, e2 in _iter_boxes(buf, body, end):
            if k2 == "mvhd":
                if buf[b2] == 1:
                    timescale = int.from_bytes(buf[b2 + 20:b2 + 24], "big")
                    duration = int.from_bytes(buf[b2 + 24:b2 + 32], "big")
                else:
                    timescale = int.from_bytes(buf[b2 + 12:b2 + 16], "big")
                    duration = int.from_bytes(buf[b2 + 16:b2 + 20], "big")
                out["duration"] = round(duration / timescale, 3) if timescale else None
            elif k2 == "trak":
                track: dict[str, Any] = {}
                for k3, b3, e3 in _iter_boxes(buf, b2, e2):
                    if k3 == "tkhd":
                        track["width"] = int.from_bytes(buf[e3 - 8:e3 - 4], "big") >> 16
                        track["height"] = int.from_bytes(buf[e3 - 4:e3], "big") >> 16
                    elif k3 == "mdia":
                        for k4, b4, _e4 in _iter_boxes(buf, b3, e3):
                            if k4 == "hdlr":
                                track["handler"] = buf[b4 + 8:b4 + 12].decode("latin-1")
                tracks.append(track)
    video = next((t for t in tracks if t.get("handler") == "vide"), {})
    out["width"] = video.get("width")
    out["height"] = video.get("height")
    out["has_audio"] = any(t.get("handler") == "soun" for t in tracks)
    return out
