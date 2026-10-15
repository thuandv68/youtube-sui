"""Phần khác nhau giữa các trang chat tạo video (Muse, Meta AI) mà hàng đợi chat cần biết."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from features.generation.domain import meta_ai, muse


@dataclass(frozen=True)
class ChatVideoSpec:
    name: str
    # Giá trị cột `provider` trong CSV.
    provider: str
    job_label: str
    expected_seconds: int
    # Luôn gửi dạng batch có mã (kể cả 1 prompt): Meta trả mã sau video nên cần mã để ghép.
    always_batch: bool
    build_batch: Callable[[list[tuple[str, str]], bool], str]
    batch_key: Callable[[list[tuple[str, str]]], str]
    match: Callable[[list[dict], list[str]], dict[str, dict]]
    timeout: Callable[[int], int]
    # Chữ của một mã cho biết hết quota (đưa prompt về hàng đợi, đổi tài khoản) thay vì lỗi prompt.
    is_quota: Callable[[str], bool]
    videos_per_chat: int
    rest_ms: int


MUSE_SPEC = ChatVideoSpec(
    name="Muse",
    provider=muse.MUSE_PROVIDER,
    job_label=muse.MUSE_JOB_LABEL,
    expected_seconds=muse.MUSE_EXPECTED_SECONDS,
    always_batch=False,
    build_batch=lambda items, first: muse.build_batch_message(items, first_in_chat=first),
    batch_key=muse.batch_match_key,
    match=muse.match_batch_reply,
    timeout=muse.batch_timeout_seconds,
    # Muse báo hết hạn mức cho cả tin (không theo từng mã): runner xét riêng bằng QUOTA_REPLY_RE.
    is_quota=lambda text: False,
    # Muse khuyên 10–15 clip/đoạn chat: context đầy thì chậm và dễ quên quy tắc.
    videos_per_chat=12,
    rest_ms=5000,
)

META_SPEC = ChatVideoSpec(
    name="Meta AI",
    provider=meta_ai.META_PROVIDER,
    job_label=meta_ai.META_JOB_LABEL,
    expected_seconds=meta_ai.META_EXPECTED_SECONDS,
    always_batch=True,
    build_batch=lambda items, first: meta_ai.build_meta_message(items, first_in_chat=first),
    batch_key=meta_ai.meta_match_key,
    match=meta_ai.match_meta_reply,
    timeout=meta_ai.meta_timeout_seconds,
    is_quota=meta_ai.is_quota_note,
    videos_per_chat=meta_ai.META_VIDEOS_PER_CHAT,
    rest_ms=meta_ai.META_REST_BETWEEN_BATCHES_MS,
)
