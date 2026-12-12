from features.generation.application.muse_runner import SETTLE_POLLS, _reply_has_settled


def test_empty_acknowledgement_does_not_finish_batch() -> None:
    replies = (
        "Đã nhận 3 prompt [B071], [B079], [B081] — tôi sẽ tạo từng video 16:9 riêng.",
        "Đã nhận 3 prompt. Tôi tạo riêng từng video 16:9 nguyên văn theo mã.",
        "Received 3 prompts. I will generate each video separately.",
        "... | ...",
    )

    for reply in replies:
        assert not _reply_has_settled([], reply, SETTLE_POLLS)


def test_empty_terminal_error_finishes_batch_after_settle_polls() -> None:
    assert _reply_has_settled([], "[B071] Không tìm thấy video", SETTLE_POLLS)


def test_video_placeholders_wait_until_every_remaining_video_has_source() -> None:
    ready = {"video": 0, "has_src": True}
    pending = {"video": 1, "has_src": False}

    assert not _reply_has_settled([ready, pending], "", SETTLE_POLLS)
    assert _reply_has_settled([ready], "", SETTLE_POLLS)


def test_stable_reply_still_waits_for_required_poll_count() -> None:
    assert not _reply_has_settled([], "Không tìm thấy video", SETTLE_POLLS - 1)
