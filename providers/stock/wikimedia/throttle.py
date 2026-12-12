"""Điều phối mọi HTTP request tới Wikimedia trong cùng một tiến trình."""

from __future__ import annotations

import threading


# Search API và tải media phải dùng cùng lock. Hai lock riêng vẫn cho phép một
# request API chạy đồng thời với một download và dễ kích hoạt rate limit theo IP.
WIKIMEDIA_REQUEST_LOCK = threading.Lock()
