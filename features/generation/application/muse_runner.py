"""Tạo video qua trang chat (Muse, Meta AI): gửi một batch prompt (1–10) mỗi tin → chờ cả batch → tải từng video
→ ghi CSV → batch kế.

Batch 1 prompt gửi đúng như trước (tin chỉ có prompt), trừ trang luôn cần mã (Meta). Batch nhiều prompt: mỗi
prompt có mã asset_id, video được ghép với mã theo chữ "[mã]" cạnh nó (ChatVideoSpec.match); không chắc thì
báo lỗi mã đó (không đoán theo thứ tự).

Hai runner (Muse + Meta AI) có thể dùng chung một hàng đợi (`queue`) và chạy song song trên cùng CSV: mỗi
runner tự lấy batch kế khi rảnh. Runner hết hạn mức trong khi runner kia còn chạy thì chỉ rút lui (`retired`),
không xóa hàng đợi chung.
"""

from __future__ import annotations

import functools
import json
import os
import re
import time
import traceback
import uuid
from pathlib import Path
from typing import Any, Callable, Protocol

from PySide6.QtCore import QObject, QTimer, Signal

from features.footage.project.beat_csv_writer import update_beat_asset_usage
from features.generation.application.chat_video_spec import MUSE_SPEC, ChatVideoSpec
from features.generation.application.video_logger import VideoLogger, compact
from features.generation.domain.models import (
    JOB_DONE,
    JOB_DOWNLOADING,
    JOB_ERROR,
    JOB_GENERATING,
    JOB_PENDING,
    VideoJob,
    expected_frame_size,
)
from features.generation.domain.mp4_probe import inspect_mp4
from features.generation.domain.muse import (
    MUSE_BATCH_DEFAULT,
    MUSE_BATCH_MAX,
    MUSE_BATCH_MIN,
    MUSE_PROVIDER,
    SUBJECT_BATCH_MAX,
    FIRST_FRAME_DIR_PARTS,
    SUBJECT_DIR_PARTS,
    build_first_frame_note,
    build_muse_message,
    build_subject_note,
    current_aspect,
    find_first_frame,
    frame_size,
    is_subject_prompt,
    load_aspect,
    load_subject,
    prompt_match_key,
    set_aspect,
)
from features.generation.project.csv_loader import output_dir_for_csv, video_path_for
from features.generation.project.job_store import (
    acquire_run_lock,
    load_chat_inflight,
    refresh_run_lock,
    release_run_lock,
    save_chat_inflight,
)

POLL_INTERVAL_MS = 5000
# Lấy lại video từ đoạn chat của batch đang chờ khi app tắt đột ngột (18/12/2026: crash native trong QtWebEngine,
# 5 video đã tạo xong trên Muse nhưng chưa tải về). Đọc đoạn chat tối đa chừng này lần, mỗi lần cách nhau chừng này ms;
# Muse còn đang tạo thì chờ tối đa RECOVER_BUSY_SEC.
RECOVER_POLLS = 6
RECOVER_POLL_MS = 4000
RECOVER_BUSY_SEC = 600
# Nghỉ giữa hai tin (ChatVideoSpec.rest_ms) và số video mỗi đoạn chat (ChatVideoSpec.videos_per_chat):
# mỗi lần Bắt đầu tạo mở đoạn chat mới, gửi đủ số video thì mở đoạn chat khác.
# Muse hết bận mà câu trả lời đứng yên chừng này lần poll thì coi là đã trả lời xong
# (vd. chỉ báo lỗi bằng chữ, không có video): báo lỗi ngay thay vì chờ hết timeout.
SETTLE_POLLS = 4
# Muse đôi khi trả một câu xác nhận trước rồi mới tạo video. Đây chưa phải kết quả cuối;
# nếu coi danh sách video rỗng là "tất cả đã sẵn sàng" (all([]) == True), runner sẽ bỏ
# đoạn chat và không tải các video xuất hiện muộn.
INTERIM_REPLY_RE = re.compile(
    r"^\s*(?:(?:\.\.\.|…)(?:\s*\|\s*(?:\.\.\.|…))*|"
    r".*(?:đã\s+nhận|tôi\s+(?:sẽ|đang)\s+tạo|i(?:'ll|\s+will)\s+(?:create|generate)|"
    r"(?:received|got)\b.*\bprompts?)\b.*)\s*$",
    re.IGNORECASE,
)
# Muse tạo từng video một trong batch và rảnh một lúc giữa hai video (18/12/2026: "[B004] [B005] [B006]", ra B006,
# hết bận ~20 s, B004 ra ~1 phút sau — tool đã chốt batch, báo B004/B005 lỗi oan, video B004 rơi sang batch sau).
# Còn mã chưa có video mà Muse không ghi chữ gì cho mã đó (không báo lỗi/từ chối) thì chờ trạng thái đứng yên
# chừng này giây rồi mới chốt (nhỏ hơn STALE_RELOAD_SECONDS).
MISSING_GRACE_SECONDS = 240
# Chưa có thẻ video nào và chữ trả lời không báo lỗi/hết lượt: chưa chốt "không có video" trước chừng này giây kể từ
# lúc gửi (18/12/2026: "Batch 5 prompt, tôi tạo lần lượt từng video..." bị chốt sau 27 s, tài khoản bị nghỉ oan).
# Muse cần hơn 1 phút cho video đầu tiên.
EMPTY_SETTLE_MIN_SECONDS = 120
ERROR_TEXT_RE = re.compile(r"lỗi|error|fail|không tìm thấy|not found|không thể|cannot|can't|unable", re.IGNORECASE)
# Gửi lỗi liên tiếp (mất đăng nhập, Muse không nhận tin...) thì dừng hàng đợi.
MAX_SEND_FAILURES = 3
# Tin hiện trong chat ngay khi bấm Gửi nhưng có thể kẹt "Vẫn đang gửi" (mất kết nối): sau chừng này giây
# Muse vẫn chưa phản hồi gì (không "đang nhập", không tin trả lời) thì mở đoạn chat mới và gửi lại batch.
SEND_STUCK_SECONDS = 60
MAX_STUCK_RETRIES = 2
# Trang điều khiển có lúc ngừng nhận cập nhật từ server (02/12/2026, batch kèm ảnh tham chiếu: đứng ở "busy,
# 1 tin trả lời, 0 video" 20 phút trong khi tải lại trang thấy đủ 3 video). Trạng thái poll đứng yên chừng này
# giây thì tải lại đúng đoạn chat rồi poll tiếp; tối đa chừng này lần mỗi batch (timeout batch vẫn áp dụng).
STALE_RELOAD_SECONDS = 300
MAX_STALE_RELOADS = 3
# Thẻ video còn "Đang tải video..." sau khi tải lại đoạn chat (2026-12-15, 1216_pri): Muse còn xử lý file, ~20 phút
# sau mới mở được trong trình xem. Chờ rồi tải lại đoạn chat + tải lại video thay vì báo lỗi ngay (gửi lại = tốn hạn mức).
VIEWER_RETRY_DELAYS_S = (90, 240, 480, 600)
# Muse báo hết hạn mức ngay trong chat (chữ chính xác chưa ghi nhận được, khớp rộng cả tiếng Anh/Việt).
QUOTA_REPLY_RE = re.compile(
    r"weekly (usage )?limit|usage limit|reached (your|the) (weekly )?limit|out of (free )?(usage|credits|tokens)"
    r"|hết hạn mức|giới hạn (hằng|hàng) tuần|hạn mức (hằng|hàng) tuần",
    re.IGNORECASE,
)
# Batch bị trả về vì hết hạn mức: gửi lại tối đa chừng này lần (sau khi đổi tài khoản), tránh lặp vô hạn.
MAX_QUOTA_RETRIES = 2
# Muse (đang chạy bằng tokens) có lúc trả "[mã] Không tìm thấy video" cho cả batch vài phút liền rồi tự hồi
# (log 14–16/10/2026), vẫn trừ tokens. Cả batch không có video → đưa về hàng đợi, báo tài khoản tạm lỗi
# (on_unavailable: đổi tài khoản / chờ); mỗi prompt gửi lại tối đa chừng này lần rồi mới báo lỗi.
MAX_EMPTY_RETRIES = 3
# Muse báo tài khoản hết lượt video trong 24 giờ ("[mã] đã hết giới hạn video 24 giờ", ghi nhận 11/2026):
# gửi lại bằng tài khoản này cũng lỗi → đưa prompt về hàng đợi, báo bộ quản lý tài khoản để đổi tài khoản khác.
# Biến thể ghi nhận 08/12/2026 không có "24h": "Hết giới hạn video", "- đã hết giới hạn video", "- hết giới hạn video".
# Theo tuần (17/12/2026): "Bạn đã đạt giới hạn tạo video hàng tuần", "giới hạn video 7 ngày đã hết".
VIDEO_LIMIT_RE = re.compile(
    r"(giới hạn|hạn mức|lượt)\s*(tạo\s*)?video\s*(trong\s*)?(24\s*(giờ|h)|7\s*ngày|(hàng|hằng)\s*tuần)"
    r"|(hết|vượt|quá|đạt)\s*(mức\s*)?(giới hạn|hạn mức|lượt)\s*(tạo\s*)?(video|ảnh|hình)"
    # Tài khoản báo tiếng Anh: "24-hour video limit reached", "image limit reached" (07/12/2026, ảnh tham chiếu),
    # cùng các cách viết tương tự ("daily video limit", "you've reached your video limit", "out of video generations").
    r"|(24[- ]?hours?|daily|per[- ]day|weekly|7[- ]?days?)\s*(video|image)?\s*(generation\s*)?(limit|quota|cap)"
    r"|(video|image)s?\s*(generation\s*)?(limit|quota|cap)\s*(has\s*been\s*|was\s*)?(reached|exceeded|hit|used up)"
    r"|(reached|hit|exceeded|used up)\s*(your|the)\s*(24[- ]?hours?\s*|daily\s*)?(video|image)\s*(generation\s*)?(limit|quota|cap)"
    r"|(out of|no (more )?)\s*(video|image)\s*(generations?|credits?|quota)",
    re.IGNORECASE,
)
# Giới hạn video theo TUẦN ("Bạn đã đạt giới hạn tạo video hàng tuần", "giới hạn video 7 ngày", ghi nhận 17/12/2026):
# khóa tài khoản tới ngày đặt lại hạn mức tuần thay vì vài giờ.
WEEKLY_LIMIT_RE = re.compile(r"(hàng|hằng)\s*tuần|7\s*ngày|weekly|7[- ]?days?|per week", re.IGNORECASE)
# Mở trang chat lỗi (tài khoản vừa bị đổi giữa chừng, hết phiên đăng nhập...): kiểm tra lại tài khoản (tự đăng nhập
# lại hoặc đổi tài khoản khác) rồi thử tiếp; lỗi liên tiếp chừng này lần mới cho luồng nghỉ. Trước 17/12/2026 lỗi
# một lần là luồng nghỉ cả lượt dù còn nhiều tài khoản ("Đã đổi tài khoản Muse", "Chưa đăng nhập Muse 2").
READY_RETRIES = 3
READY_RETRY_MS = 3000
# Mỗi prompt bị trả về vì tài khoản hết lượt tối đa chừng này lần rồi mới báo lỗi. Lỗi do tài khoản, không do prompt:
# mỗi lần tài khoản đó bị khóa, hết tài khoản thì bộ quản lý dừng hàng đợi — nên đặt cao (17/12/2026: 6 lần
# làm clip bị báo lỗi oan khi nhiều tài khoản liên tiếp hết lượt tuần).
MAX_LIMIT_RETRIES = 40
# Muse báo tài khoản không được tạo video ở quốc gia/khu vực của nó ("Tính năng tạo video hiện không khả dụng ở
# quốc gia/khu vực của tài khoản này", có tài khoản báo tiếng Anh): gửi lại bằng tài khoản này cũng vô ích → bắt ngay
# khi thấy (không chờ trả lời xong), đưa batch về hàng đợi, khóa tài khoản và đổi sang tài khoản khác.
REGION_BLOCK_RE = re.compile(
    r"(không|chưa)\s+(còn\s+)?(khả dụng|hỗ trợ|được hỗ trợ|có sẵn|được phép|hoạt động)[^.!?]{0,60}"
    r"(quốc gia|khu vực|vùng lãnh thổ|lãnh thổ)"
    r"|(quốc gia|khu vực|vùng lãnh thổ|lãnh thổ)[^.!?]{0,60}(không|chưa)\s+(được\s+)?(khả dụng|hỗ trợ|có sẵn|cho phép)"
    r"|(not|n't|un)\s*(yet\s+|currently\s+)?(available|supported|offered|allowed)[^.!?]{0,60}"
    r"\b(countr(y|ies)|regions?|territor(y|ies)|locations?)\b"
    r"|\b(countr(y|ies)|regions?|territor(y|ies)|locations?)\b[^.!?]{0,40}(not|n't|un)\s*(yet\s+)?(available|supported)",
    re.IGNORECASE,
)
# Mỗi prompt bị trả về vì hạn chế khu vực tối đa chừng này lần (mỗi lần một tài khoản khác) rồi mới báo lỗi.
MAX_REGION_RETRIES = 6
# Muse trả lời bằng câu báo tiến độ ("Đang tạo 3 video.") rồi hết bận, thẻ video hiện sau đó (17/12/2026: tool
# tưởng đã trả lời xong không có video, bỏ đoạn chat, trong khi 3 video vẫn ra sau đó). Câu trả lời mới nhất là câu
# báo tiến độ và chưa có thẻ video nào → chưa xong: chờ tiếp (tải lại đoạn chat khi đứng yên, timeout batch vẫn áp dụng).
PROGRESS_REPLY_RE = re.compile(
    # "Video của bạn đang được tạo." (18/12/2026): có chữ "được" xen giữa, Muse rảnh luôn, thẻ video hiện sau vài phút.
    r"\b(đang|sẽ|bắt đầu)\s+(được\s+)?(tạo|dựng|render|xử lý)"
    # "tôi tạo lần lượt từng video" (18/12/2026)
    r"|\b(tôi|mình)\s+(sẽ\s+)?(tạo|làm|dựng)\b|lần lượt|từng video"
    # "Bắt đầu 3 video khẩu trang ... [T1]–[T3], tạo khung đầu ... rồi dựng video 9:16" (20/12/2026): Muse rảnh
    # ngay sau câu này, thẻ video hiện sau ~2 phút; trước đây bị coi là "không trả video" và cho tài khoản nghỉ oan.
    r"|^\s*bắt đầu\b|\brồi\s+(tạo|dựng|render)\b|\btạo khung đầu\b"
    r"|\b(generating|creating|rendering|working on|will (now )?(create|generate)|being (generated|created|rendered|processed))\b"
    r"|^\s*(starting|start)\b",
    re.IGNORECASE,
)
CODES_ONLY_RE = re.compile(r"(\s*\[[A-Za-z0-9_-]+\]\s*)+")
# Prompt bị từ chối thật (nội dung) thì không gửi lại.
POLICY_NOTE_RE = re.compile(r"vi phạm|chính sách|từ chối|policy|violat|refus|not allowed|không được phép", re.IGNORECASE)
MIME_EXT = {"video/mp4": "mp4", "video/webm": "webm", "video/quicktime": "mov"}


def _reply_has_settled(videos: list[dict[str, Any]], reply: str, settle_count: int) -> bool:
    """Chỉ coi lượt trả lời đứng yên là xong khi có media sẵn sàng hoặc chữ kết quả cuối.

    Câu xác nhận nhận prompt và dấu ``...`` là trạng thái trung gian của Muse. Đặc biệt
    không dùng ``all(videos)`` trực tiếp vì ``all([])`` trả True.
    """
    if settle_count < SETTLE_POLLS:
        return False
    if videos:
        return all(video.get("has_src") for video in videos)
    text = str(reply or "").strip()
    return bool(text) and INTERIM_REPLY_RE.search(text) is None


def _reference_signature(job: VideoJob) -> tuple[str, ...]:
    """Khóa ổn định cho một bộ ảnh ref; thứ tự khai báo không làm tách batch."""
    return tuple(
        sorted(
            {
                os.path.normcase(os.path.realpath(str(path)))
                for path in job.reference_paths
                if str(path).strip()
            }
        )
    )


def _take_muse_batch_jobs(queue: list[VideoJob], limit: int) -> list[VideoJob]:
    """Lấy prefix an toàn: không-ref đi cùng không-ref, cùng bộ ref đi cùng nhau.

    Không vượt qua ranh giới đổi ref để một attachment không bị áp nhầm sang prompt khác.
    """
    window = queue[: max(1, int(limit))]
    if not window:
        return []
    signature = _reference_signature(window[0])
    jobs: list[VideoJob] = []
    for job in window:
        if _reference_signature(job) != signature:
            break
        jobs.append(job)
    return jobs


def _shared_reference_paths(jobs: list[VideoJob]) -> list[str]:
    """Trả ảnh gắn một lần cho batch khi mọi prompt dùng cùng đúng một bộ ref."""
    if not jobs or not jobs[0].reference_paths:
        return []
    signature = _reference_signature(jobs[0])
    if not signature or any(_reference_signature(job) != signature for job in jobs[1:]):
        return []
    return list(jobs[0].reference_paths)


def tail_batch_size(remaining: int, size: int, lanes: int) -> int:
    """Số prompt một luồng lấy khi nhiều luồng chung hàng đợi.

    Còn nhiều hơn một batch nhưng chưa đủ cho mọi luồng một batch đầy: chia đều để các luồng xong gần cùng lúc
    (vd. còn 6, batch 5, 2 luồng → 3 + 3 thay vì 5 + 1). Phần còn lại sau đó luôn ≤ 1 batch nên luồng sau lấy hết.
    """
    if lanes <= 1 or remaining <= size or remaining >= size * lanes:
        return size
    return min(size, -(-remaining // lanes))


def _guarded(method):
    """Callback từ Qt: lỗi Python bất ngờ ghi vào file log thay vì mất trong stderr."""

    @functools.wraps(method)
    def wrapper(self, *args, **kwargs):
        try:
            return method(self, *args, **kwargs)
        except Exception as exc:  # noqa: BLE001
            self.logger.write("DIAG", f"EXCEPTION trong {method.__name__}:\n{traceback.format_exc()}")
            self.log_message.emit("ERROR", f"Lỗi nội bộ {self.spec.name} ({method.__name__}): {exc!r}. Xem file log.")
            return None

    return wrapper


class MuseClientLike(Protocol):
    def ensure_ready(self, callback: Any) -> None: ...  # noqa: E704
    def open_new_chat(self, callback: Any) -> None: ...  # noqa: E704
    def send_message(self, message: str, key: str, callback: Any) -> None: ...  # noqa: E704
    def send_message_with_attachments(
        self, message: str, key: str, paths: list[str], callback: Any
    ) -> None: ...  # noqa: E704
    def attach_images(self, paths: list[str], callback: Any) -> None: ...  # noqa: E704
    def poll(self, key: str, callback: Any) -> None: ...  # noqa: E704
    def download_video(self, key: str, index: int, callback: Any, asset_id: str = "") -> None: ...  # noqa: E704


class MuseRunner(QObject):
    """Hàng đợi 1 đoạn chat, mỗi tin 1 batch. Dừng = không gửi tin mới; batch đang tạo vẫn được chờ và tải về.

    Tên giữ từ khi chỉ có Muse; `spec` quyết định trang chat (MUSE_SPEC / META_SPEC).
    """

    job_changed = Signal(object)
    log_message = Signal(str, str)
    running_changed = Signal(bool)
    alert = Signal(str, str)
    video_saved = Signal()

    def __init__(
        self,
        client: MuseClientLike,
        parent: QObject | None = None,
        *,
        spec: ChatVideoSpec = MUSE_SPEC,
        queue: list[VideoJob] | None = None,
        lock_owner: str = "",
        logger: VideoLogger | None = None,
    ) -> None:
        super().__init__(parent)
        self.client = client
        self.spec = spec
        self.csv_path: Path | None = None
        self.running = False
        self.stopping = False
        # Đã rút lui vì hết hạn mức/lỗi khi runner kia còn chạy: không tự chạy lại cho tới lần Bắt đầu tạo sau.
        self.retired = False
        # Runner khác đang chạy chung hàng đợi (bộ điều phối gán): có thì hết hạn mức chỉ rút lui.
        self.peer_active: Callable[[], bool] | None = None
        # Trang báo hết quota trong câu trả lời (theo từng mã): báo cho bộ quản lý tài khoản.
        self.on_quota: Callable[[], None] | None = None
        # Cả batch không có video (lỗi tạm phía trang): báo cho bộ quản lý tài khoản; None = báo lỗi từng mã như cũ.
        self.on_unavailable: Callable[[], None] | None = None
        # Trang báo tài khoản hết lượt video 24 giờ: báo bộ quản lý tài khoản (khóa tài khoản, đổi sang tài khoản khác).
        # on_video_limit(weekly): True = hết lượt video theo tuần (khóa tới ngày đặt lại tuần).
        self.on_video_limit: Callable[[bool], None] | None = None
        self._limit_retries: dict[str, int] = {}
        # Trang báo tài khoản bị hạn chế tạo video theo quốc gia/khu vực: báo bộ quản lý tài khoản (khóa, đổi tài khoản).
        self.on_region_blocked: Callable[[], None] | None = None
        self._region_retries: dict[str, int] = {}
        # Chủ thể có thật của tập (footage/anh_tham_chieu/): {"name", "names", "images"} hoặc None.
        self._subject: dict | None = None
        self._batch_subject = False
        # Số lần mỗi job (theo asset_id) đã bị trả về vì batch trống video.
        self._empty_retries: dict[str, int] = {}
        # Số prompt mỗi tin; đổi giữa chừng thì áp dụng từ batch kế tiếp.
        self.batch_size = MUSE_BATCH_DEFAULT
        # Số luồng đang cùng lấy việc từ hàng đợi chung (bộ điều phối gán): dùng để chia đều phần cuối hàng đợi.
        self.lane_count: Callable[[], int] | None = None
        # Hàng đợi có thể dùng chung giữa hai runner: chỉ sửa tại chỗ, không gán list mới.
        self._queue: list[VideoJob] = queue if queue is not None else []
        # Batch đang chờ Muse / đang tải; job xong hoặc lỗi thì rời batch.
        self._batch: list[VideoJob] = []
        self._batch_mode = False
        self._batch_count = 0
        self._batch_started = 0.0
        self._key = ""
        self._last_reply = ""
        self._settle_sig = ""
        self._settle_count = 0
        self._grace_logged = False
        # Chỉ poll sau khi Muse xác nhận đã nhận tin: tránh bắt nhầm video của lần gửi cùng prompt trước đó.
        self._sent = False
        self._sent_at = 0.0
        # Muse đã phản hồi tin (đang nhập/đang tạo video/có tin trả lời): tin chắc chắn đã tới server.
        self._acked = False
        self._stuck_retries = 0
        self._poll_state = ""
        # Lúc trạng thái poll đổi lần cuối, và số lần đã tải lại đoạn chat cho batch này.
        self._state_since = 0.0
        self._stale_reloads = 0
        # allow_resubmit gốc của job trong batch, để trả lại khi phải gửi lại batch bị kẹt.
        self._batch_resubmit: dict[int, bool] = {}
        self._downloads: list[tuple[VideoJob, int]] = []
        self._downloading = False
        # Số lần đã chờ tải lại theo mã, và số video đang chờ hẹn giờ tải lại (chặn poll trong lúc chờ).
        self._viewer_retries: dict[str, int] = {}
        self._viewer_waiting = 0
        self._send_failures = 0
        # Số prompt đã gửi trong đoạn chat hiện tại; -1 = chưa mở đoạn chat nào cho phiên này.
        self._chat_sent = -1
        # Đoạn chat hiện tại đã nhắc quy tắc batch (True) hay quy tắc 1 video/tin (False).
        self._chat_batch_mode = False
        # Kiểm tra trước mỗi tin (hạn mức/đổi tài khoản): gate(callback(ok, thông báo, đã đổi tài khoản)).
        self.account_gate: Callable[[Callable[[bool, str, bool], None]], None] | None = None
        self._gating = False
        # Mỗi lần gate một số; Dừng tăng số này để bỏ kết quả gate cũ về muộn (17/12/2026: gate đang chờ tài khoản
        # hết tạm nghỉ tới 10:05 còn treo sau Dừng → Bắt đầu tạo lại không kiểm tra tài khoản, không thấy tài khoản mới).
        self._gate_seq = 0
        self._quota_retries = 0
        # Hai runner chung CSV dùng chung chủ khóa (không chặn nhau).
        self._lock_owner = lock_owner or f"muse-{os.getpid()}-{uuid.uuid4().hex[:8]}"
        self._lock_held = False
        # Đang lấy lại video từ đoạn chat cũ (sau crash): không gửi tin mới cho tới khi xong.
        self._recovering = False
        self._recover_cancelled = False
        self._recover_jobs: list[VideoJob] = []
        # Bản ghi batch đang chờ đã ghi ra đĩa lần cuối (tránh ghi lại khi không đổi).
        self._inflight_sig = ""
        self.logger = logger or VideoLogger()
        self._diag_prefix = spec.name.lower().replace(" ", "")
        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(POLL_INTERVAL_MS)
        self._poll_timer.timeout.connect(self._poll)
        self._polling = False
        self._next_timer = QTimer(self)
        self._next_timer.setSingleShot(True)
        self._next_timer.timeout.connect(self._next)
        diag = getattr(client, "diag", None)
        if diag is not None:
            diag.connect(lambda message: self._diag(f"{self._diag_prefix}: {message}"))

    # ---------- lệnh từ UI ----------

    def set_project(self, csv_path: str | Path, *, start_log: bool = True) -> None:
        self.csv_path = Path(csv_path).resolve()
        if start_log:
            log_path = self.logger.start(self.csv_path)
            self.log_message.emit("INFO", f"Log chi tiết tạo video: {log_path}")
        self._diag(f"{self._diag_prefix} output_dir={output_dir_for_csv(self.csv_path)}")

    def set_batch_size(self, size: int) -> None:
        self.batch_size = max(MUSE_BATCH_MIN, min(MUSE_BATCH_MAX, int(size)))

    def record(self, level: str, message: str) -> None:
        self._log(level, message)

    def enqueue(self, jobs: list[VideoJob], *, allow_resubmit: bool = False) -> int:
        if self.csv_path is None:
            return 0
        added = 0
        for job in jobs:
            if job in self._batch or job in self._queue:
                continue
            job.status = JOB_PENDING
            job.error = ""
            job.allow_resubmit = allow_resubmit
            self._queue.append(job)
            self.job_changed.emit(job)
            added += 1
        if added and not self.running:
            self.retired = False
            self._begin()
        return added

    def resume(self) -> bool:
        """Chạy tiếp với hàng đợi (chung) đang có việc; dùng khi runner kia trả việc về hàng đợi rồi dừng."""
        if self.running or self.retired or self.csv_path is None or not self._queue:
            return False
        self._begin()
        return True

    def stop(self) -> None:
        if self._recovering:
            self._recover_cancelled = True
        if not self.running:
            return
        self.stopping = True
        self._next_timer.stop()
        self._cancel_gate()
        dropped = self._queue[:]
        self._queue.clear()
        for job in dropped:
            self.job_changed.emit(job)
        if self._batch:
            ids = ", ".join(job.asset_id for job in self._batch)
            self._log("INFO", f"Đã dừng gửi tin mới. Đang chờ {self.spec.name} trả video {ids}.")
        self._finish_if_idle()

    def _give_up(self, message: str) -> None:
        """Không gửi tiếp được (hết hạn mức, lỗi đăng nhập...). Runner kia còn chạy thì để lại hàng đợi cho nó."""
        self.retired = True
        if self.peer_active is not None and self.peer_active():
            self._log("WARN", f"{message} Dừng {self.spec.name}, phần còn lại do luồng khác tạo tiếp.")
            self.stopping = True
            self._next_timer.stop()
            self._finish_if_idle()
            return
        self._log("ERROR", message)
        self.alert.emit("ERROR", message)
        self.stop()

    def shutdown(self) -> None:
        """Đóng app: bỏ hàng đợi, không chờ video đang tạo, nhả khóa CSV."""
        self.stop()
        self._release_lock()

    def active_count(self) -> int:
        return len(self._batch)

    def queued_count(self) -> int:
        return len(self._queue)

    def is_queued(self, job: VideoJob) -> bool:
        return job in self._queue

    # ---------- vòng chạy ----------

    def _begin(self) -> None:
        assert self.csv_path is not None
        try:
            ok, holder = acquire_run_lock(self.csv_path, self._lock_owner)
        except OSError as exc:
            ok, holder = True, {}
            self._diag(f"không ghi được khóa CSV (bỏ qua): {exc!r}")
        if not ok:
            message = (
                f"CSV này đang được một phiên tạo video khác dùng (pid {holder.get('pid')}). "
                "Chờ phiên đó xong rồi bấm Bắt đầu tạo."
            )
            self._log("ERROR", message)
            self.alert.emit("ERROR", message)
            dropped = self._queue[:]
            self._queue.clear()
            for job in dropped:
                self.job_changed.emit(job)
            return
        self._lock_held = True
        self.running = True
        self.stopping = False
        self._send_failures = 0
        self._stuck_retries = 0
        self._quota_retries = 0
        self._empty_retries.clear()
        self._limit_retries.clear()
        self._chat_sent = -1
        set_aspect(load_aspect(self.csv_path.parent))
        self._frame_dir = self.csv_path.parent.joinpath(*FIRST_FRAME_DIR_PARTS)
        framed = sum(1 for job in self._queue if self._first_frame(job))
        if framed:
            self._log("INFO", f"Ảnh khung đầu riêng: {framed} clip (mỗi clip 1 tin, Muse giữ nguyên ảnh làm khung đầu).")
        self._subject = load_subject(self.csv_path.parent.joinpath(*SUBJECT_DIR_PARTS))
        if self._subject:
            count = sum(1 for job in self._queue if self._is_subject(job))
            self._log(
                "INFO",
                f"Chủ thể có thật: {self._subject['name']} · {len(self._subject['images'])} ảnh thật · {count} clip có "
                f"chủ thể (ảnh khung đầu sửa từ ảnh thật, tối đa {SUBJECT_BATCH_MAX} clip/tin).",
            )
        self.running_changed.emit(True)
        self._log("INFO", f"Bắt đầu tạo video bằng {self.spec.name} ({current_aspect()}, {self.batch_size} prompt/tin), hàng đợi còn {len(self._queue)}.")
        self._poll_timer.start()
        self._next()

    def _drop_existing(self) -> None:
        """Bỏ khỏi hàng đợi các dòng đã có file video (trừ khi người dùng bấm Tạo lại)."""
        if self.csv_path is None:
            return
        keep: list[VideoJob] = []
        for job in self._queue:
            existing = video_path_for(self.csv_path, job.asset_id)
            if not job.allow_resubmit and existing.is_file():
                job.status = JOB_DONE
                job.path = str(existing)
                self._log("INFO", f"{job.asset_id} đã có file {existing.name}, không gửi lại.")
                self.job_changed.emit(job)
            else:
                keep.append(job)
        self._queue[:] = keep

    @_guarded
    def _next(self) -> None:
        if self._batch or self._gating or self._recovering:
            return
        if not self.stopping:
            self._drop_existing()
        if self.stopping or not self._queue:
            self._finish_if_idle()
            return
        if self.account_gate is not None:
            self._gating = True
            self._gate_seq += 1
            seq = self._gate_seq
            self.account_gate(lambda ok, message, switched: self._on_gate(ok, message, switched, seq))
            return
        self._open_chat_or_send()

    def _cancel_gate(self) -> None:
        """Bỏ gate đang chờ (vd. chờ tài khoản hết tạm nghỉ): kết quả về sau bị bỏ qua, lần chạy sau gate lại từ đầu."""
        if self._gating:
            self._gating = False
            self._gate_seq += 1
            cancel = getattr(self.account_gate, "__self__", None)
            if cancel is not None and hasattr(cancel, "cancel_wait"):
                cancel.cancel_wait()

    @_guarded
    def _on_gate(self, ok: bool, message: str, switched: bool, seq: int | None = None) -> None:
        if seq is not None and seq != self._gate_seq:
            self._diag(f"bỏ kết quả kiểm tra tài khoản cũ (ok={ok})")
            return
        self._gating = False
        if self.stopping or not self._queue or self._batch:
            self._finish_if_idle()
            return
        if not ok:
            self._give_up(message)
            return
        if switched:
            # Tài khoản mới: đoạn chat cũ thuộc tài khoản khác, mở đoạn chat mới.
            self._chat_sent = -1
            self._quota_retries = 0
        self._open_chat_or_send()

    def _open_chat_or_send(self) -> None:
        batch_mode = self.batch_size > 1 or self.spec.always_batch
        limit = self.spec.videos_per_chat
        if self._chat_sent < 0 or self._chat_sent >= limit or batch_mode != self._chat_batch_mode:
            self._log("INFO", f"Mở đoạn chat {self.spec.name} mới (tối đa {limit} video/đoạn chat).")
            self._chat_sent = 0
            self._chat_batch_mode = batch_mode
            self.client.open_new_chat(self._on_ready)
            return
        self.client.ensure_ready(self._on_ready)

    @_guarded
    def _on_ready(self, ok: bool, message: str) -> None:
        if self.stopping or not self._queue or self._batch:
            self._finish_if_idle()
            return
        if not ok:
            self._ready_failures = getattr(self, "_ready_failures", 0) + 1
            if self.account_gate is not None and self._ready_failures <= READY_RETRIES:
                self._log(
                    "WARN",
                    f"{self.spec.name} chưa mở được chat ({message}): kiểm tra lại tài khoản rồi thử tiếp "
                    f"({self._ready_failures}/{READY_RETRIES}).",
                )
                self._chat_sent = -1
                self._next_timer.start(READY_RETRY_MS)
                return
            self._give_up(f"Không dùng được {self.spec.name}: {message}")
            return
        self._ready_failures = 0
        size = self.batch_size if self._chat_batch_mode else 1
        if size > 1 and self.lane_count is not None:
            size = tail_batch_size(len(self._queue), size, self.lane_count())
        jobs = self._take_jobs(size)
        if not jobs:
            if self.peer_active is not None and self.peer_active():
                # Chỉ còn clip cần ảnh mà trang này không làm được: để lại cho Muse.
                self._log("INFO", f"Phần còn lại cần ảnh tham chiếu, để Muse tạo. Dừng {self.spec.name}.")
                self.retired = True
                self.stopping = True
                self._finish_if_idle()
            else:
                self._give_up(f"{self.spec.name} không hỗ trợ ảnh tham chiếu; hãy chọn Muse cho các dòng này.")
            return
        self._submit(jobs)

    def _is_subject(self, job: VideoJob) -> bool:
        return bool(self._subject) and is_subject_prompt(job.prompt, self._subject["names"])

    def _first_frame(self, job: VideoJob) -> str | None:
        folder = getattr(self, "_frame_dir", None)
        if folder is None or self.spec.provider != MUSE_PROVIDER or not folder.is_dir():
            return None
        return find_first_frame(folder, job.asset_id)

    def _take_jobs(self, size: int) -> list[VideoJob]:
        """Lấy batch không trộn clip thường, chủ thể thật, hay các bộ ảnh ref khác nhau."""
        # Ảnh khung đầu tự dò chỉ thuộc một clip. Ảnh ref khai báo trực tiếp trong CSV
        # có độ ưu tiên cao hơn và được gom theo bộ ảnh bởi _take_muse_batch_jobs.
        framed = [job for job in self._queue if not job.reference_paths and self._first_frame(job)]
        if framed:
            self._queue.remove(framed[0])
            return [framed[0]]
        if self.spec.provider != MUSE_PROVIDER:
            # Meta AI không có luồng gắn file; các job cần ảnh phải được Muse xử lý.
            jobs = [job for job in self._queue if not job.reference_paths and not self._is_subject(job)][:size]
        else:
            # Giữ thứ tự và dừng ngay khi loại/bộ ảnh đổi để attachment không áp nhầm prompt.
            candidates = _take_muse_batch_jobs(self._queue, size)
            subject = self._is_subject(candidates[0]) if candidates else False
            limit = min(size, SUBJECT_BATCH_MAX) if subject else size
            jobs = []
            for job in candidates:
                if self._is_subject(job) != subject or len(jobs) >= limit:
                    break
                jobs.append(job)
        for job in jobs:
            self._queue.remove(job)
        return jobs

    def _submit(self, jobs: list[VideoJob]) -> None:
        now = time.time()
        # Tin đầu tiên của đoạn chat mới kèm phần nhắc quy tắc; gửi lỗi thì tin kế tiếp vẫn là tin đầu.
        first_in_chat = self._chat_sent == 0
        if self._chat_batch_mode:
            items = [(job.asset_id, job.prompt) for job in jobs]
            message = self.spec.build_batch(items, first_in_chat)
            self._key = self.spec.batch_key(items)
        else:
            message = build_muse_message(jobs[0].prompt, first_in_chat=first_in_chat)
            self._key = prompt_match_key(jobs[0].prompt)
        self._batch = list(jobs)
        self._batch_mode = self._chat_batch_mode
        self._batch_count = len(jobs)
        self._batch_started = now
        self._last_reply = ""
        self._settle_sig = ""
        self._settle_count = 0
        self._grace_logged = False
        self._sent = False
        self._acked = False
        self._poll_state = ""
        self._state_since = now
        self._stale_reloads = 0
        self._downloads = []
        self._batch_resubmit = {id(job): job.allow_resubmit for job in jobs}
        for job in jobs:
            job.allow_resubmit = False
            job.status = JOB_GENERATING
            job.error = ""
            job.started_at = now
            job.finished_at = 0.0
            job.expected_seconds = self.spec.expected_seconds
            job.label = self.spec.job_label
            job.media = {}
            self.job_changed.emit(job)
        ids = ", ".join(job.asset_id for job in jobs)
        name = self.spec.name
        references = _shared_reference_paths(jobs) if self.spec.provider == MUSE_PROVIDER else []
        ref_note = f" kèm ảnh ref {', '.join(Path(path).name for path in references)}" if references else ""
        self._log(
            "INFO",
            f"Gửi {ids} lên {name}{ref_note}."
            if len(jobs) == 1
            else f"Gửi batch {len(jobs)} prompt lên {name}{ref_note}: {ids}.",
        )
        rows = ",".join(str(job.row_number) for job in jobs)
        self._diag(f"send {ids} rows={rows} key={self._key!r} message={compact(message)}")
        batch = self._batch
        subject = self._subject if self.spec.provider == MUSE_PROVIDER and all(self._is_subject(j) for j in jobs) else None
        self._batch_subject = subject is not None
        # Ảnh khai báo trên dòng CSV có độ ưu tiên cao hơn bộ ảnh chủ thể dùng chung.
        refs = list(references)
        frame = self._first_frame(jobs[0]) if not refs and len(jobs) == 1 else None
        if frame:
            subject = {"name": f"khung đầu {jobs[0].asset_id}"}
            refs = [frame]
            note = build_first_frame_note(Path(frame).name)
            rules_end = message.find("\n\n")
            message = message[: rules_end + 2] + note + message[rules_end + 2 :] if first_in_chat and rules_end >= 0 else note + message
        elif subject:
            if not refs:
                refs = list(subject["images"])
            # Lệnh đặt sau phần nhắc quy tắc (nếu có), trước danh sách prompt; gắn ảnh thật ở MỌI tin có chủ thể.
            note = build_subject_note(subject["name"], [Path(p).name for p in refs], subject.get("guide", ""))
            rules_end = message.find("\n\n")
            message = message[: rules_end + 2] + note + message[rules_end + 2 :] if first_in_chat and rules_end >= 0 else note + message

        def send() -> None:
            self.client.send_message(message, self._key, lambda ok, error: self._on_sent(batch, ok, error))

        if not refs:
            send()
            return
        if subject:
            self._log("INFO", f"Clip có chủ thể {subject['name']}: đính kèm {len(refs)} ảnh thật, Muse sửa ảnh làm khung đầu.")

        def on_attached(ok: bool, error: str) -> None:
            if batch is not self._batch:
                return
            if not ok:
                if references:
                    # Ref chỉ định rõ trong CSV là đầu vào bắt buộc; không gửi sai yêu cầu khi thiếu ảnh.
                    self._on_sent(batch, False, error)
                    return
                # Bộ ảnh chủ thể là lớp tăng chất lượng: giữ hành vi fallback của luồng cũ.
                self._log("WARN", f"Không đính kèm được ảnh thật ({error}); gửi tin không kèm ảnh, soát chủ thể kỹ các mã này.")
            send()

        self.client.attach_images(refs, on_attached)

    @_guarded
    def _on_sent(self, batch: list[VideoJob], ok: bool, error: str) -> None:
        if batch is not self._batch:
            return
        if ok:
            self._send_failures = 0
            self._chat_sent += len(batch)
            self._sent = True
            self._sent_at = time.time()
            self._state_since = self._sent_at
            self._diag(f"{self.spec.name} đã nhận tin {', '.join(job.asset_id for job in batch)}")
            self._sync_inflight()
            return
        self._send_failures += 1
        for job in list(batch):
            self._fail(job, f"Không gửi được tin: {error}")
        if self._send_failures >= MAX_SEND_FAILURES and not self.stopping:
            self._give_up(f"Gửi tin {self.spec.name} lỗi {self._send_failures} lần liên tiếp. Kiểm tra tab Đăng nhập {self.spec.name}.")
            return
        self._schedule_next()

    @_guarded
    def _poll(self) -> None:
        if self._lock_held and self.csv_path is not None:
            try:
                refresh_run_lock(self.csv_path, self._lock_owner)
            except OSError as exc:
                self._diag(f"không làm mới được khóa CSV: {exc!r}")
        if not self._batch or self._polling or not self._sent or self._downloading or self._downloads or self._viewer_waiting:
            return
        timeout = self.spec.timeout(self._batch_count)
        if time.time() - self._batch_started > timeout:
            reply = f" {self.spec.name} trả lời: \"{self._last_reply[:200]}\"" if self._last_reply else ""
            for job in list(self._batch):
                self._fail(job, f"Quá {timeout // 60} phút chưa có video.{reply}")
            self._schedule_next()
            return
        self._polling = True
        batch = self._batch
        self.client.poll(self._key, lambda result, error: self._on_poll(batch, result, error))

    @_guarded
    def _on_poll(self, batch: list[VideoJob], result: dict[str, Any] | None, error: str) -> None:
        self._polling = False
        if batch is not self._batch or self._downloads or self._downloading or self._viewer_waiting:
            return
        # URL đoạn chat chỉ có sau khi Muse tạo thread (/thread/new → /thread/<uuid>): cập nhật bản ghi khôi phục.
        self._sync_inflight()
        if error or not (result or {}).get("ok"):
            self._diag(f"poll {self._batch_ids()} lỗi: {error or compact(result)}")
            self._reload_if_stale()
            return
        data = (result or {}).get("data") or {}
        texts = [str(t) for t in data.get("texts") or []]
        reply = " | ".join(texts)
        if reply != self._last_reply:
            self._last_reply = reply
            self._diag(f"poll {self._batch_ids()}: {compact(data)}")
            if texts:
                self._log("INFO", f"{self.spec.name} ({self._batch_ids()}): {texts[-1][:160]}")
        busy = bool(data.get("busy"))
        seq = [item for item in data.get("seq") or [] if isinstance(item, dict)]
        videos = [item for item in seq if "video" in item]
        if not any(v.get("has_src") for v in videos) and self._handle_region_block(batch, texts, data):
            return
        if not videos and self._handle_limit_early(batch, texts):
            return
        replies = int(data.get("reply_count") or 0)
        state = (
            f"busy={busy} sending={bool(data.get('sending'))} status={data.get('status')!r} replies={replies} "
            f"path={data.get('path')} videos={sum(1 for v in videos if v.get('has_src'))}/{len(videos)}"
        )
        if state != self._poll_state:
            self._poll_state = state
            self._state_since = time.time()
            self._diag(f"poll {self._batch_ids()} sau {int(time.time() - self._sent_at)}s: {state}")
        elif self._acked and self._reload_if_stale():
            return
        elif self._broken_after_reloads(busy, videos):
            self._log(
                "WARN",
                f"{self.spec.name}: batch {self._batch_ids()} có thẻ video nhưng file không mở được sau "
                f"{MAX_STALE_RELOADS} lần tải lại — chốt batch, video hỏng báo lỗi để chạy lại.",
            )
            if self._batch_mode:
                self._resolve_batch(batch, self.spec.match(seq, [job.asset_id for job in batch]))
            else:
                self._resolve_single(batch[0], videos, True)
            return
        if busy or replies:
            self._acked = True
            self._stuck_retries = 0
        elif not self._acked and time.time() - self._sent_at > SEND_STUCK_SECONDS:
            self._resend_stuck(batch, state)
            return
        # Muse hết bận và câu trả lời đứng yên vài lần poll = đã trả lời xong.
        sig = json.dumps(seq, ensure_ascii=False, sort_keys=True)
        if busy or not seq or sig != self._settle_sig:
            self._settle_sig = sig
            self._settle_count = 0
        else:
            self._settle_count += 1
        settled = (
            _reply_has_settled(videos, reply, self._settle_count)
            and not self._still_generating(texts, videos)
            and (
                bool(videos)
                or time.time() - self._sent_at >= EMPTY_SETTLE_MIN_SECONDS
                or any(ERROR_TEXT_RE.search(t) or VIDEO_LIMIT_RE.search(t) or QUOTA_REPLY_RE.search(t) for t in texts)
            )
        )
        if not self._batch_mode:
            self._resolve_single(batch[0], videos, settled)
            return
        match = self.spec.match(seq, [job.asset_id for job in batch])
        all_ready = all(match[job.asset_id]["video"] is not None and match[job.asset_id]["has_src"] for job in batch)
        if settled and not all_ready and self._awaiting_more(batch, match, texts):
            return
        if (all_ready and not busy) or settled:
            self._resolve_batch(batch, match)

    def _awaiting_more(self, batch: list[VideoJob], match: dict[str, dict[str, Any]], texts: list[str]) -> bool:
        """Đã có video cho một phần batch, các mã còn lại chưa có video lẫn chữ nào: Muse có thể đang tạo video kế
        tiếp (rảnh giữa hai video). Chờ tới MISSING_GRACE_SECONDS kể từ lần trạng thái đổi gần nhất."""
        if not any(match[job.asset_id]["video"] is not None for job in batch):
            return False
        joined = " ".join(texts)
        if VIDEO_LIMIT_RE.search(joined) or QUOTA_REPLY_RE.search(joined) or POLICY_NOTE_RE.search(joined):
            return False
        missing = [job for job in batch if match[job.asset_id]["video"] is None]
        if not missing or any(match[job.asset_id]["note"] or match[job.asset_id]["conflict"] for job in missing):
            return False
        waited = time.time() - self._state_since
        if waited >= MISSING_GRACE_SECONDS:
            return False
        if not self._grace_logged:
            self._grace_logged = True
            self._log(
                "INFO",
                f"{self.spec.name} chưa trả video cho {', '.join(job.asset_id for job in missing)}: "
                f"chờ thêm tối đa {MISSING_GRACE_SECONDS // 60} phút (Muse tạo từng video một).",
            )
        return True

    @staticmethod
    def _still_generating(texts: list[str], videos: list[dict[str, Any]]) -> bool:
        """Chưa có thẻ video nào và câu trả lời mới nhất chỉ báo "đang tạo" (không kèm lỗi/hết lượt)."""
        if videos or not texts:
            return False
        last = texts[-1]
        if VIDEO_LIMIT_RE.search(last) or QUOTA_REPLY_RE.search(last) or ERROR_TEXT_RE.search(last):
            return False
        # Chỉ có các mã "[B012_A013] [B014_A015]" (Muse ghi mã trước, thẻ video hiện sau) cũng là chưa xong.
        return bool(PROGRESS_REPLY_RE.search(last) or CODES_ONLY_RE.fullmatch(last))

    def _handle_region_block(self, batch: list[VideoJob], texts: list[str], data: dict[str, Any]) -> bool:
        """Muse báo tài khoản bị hạn chế tạo video theo quốc gia/khu vực: trả batch về hàng đợi, đổi tài khoản ngay."""
        notices = [str(t) for t in data.get("notices") or []]
        hit = next((m for m in (REGION_BLOCK_RE.search(t) for t in texts + notices) if m), None)
        if hit is None:
            return False
        text = hit.string[:200]
        ids = self._batch_ids()
        if self.on_region_blocked is None or any(
            self._region_retries.get(job.asset_id, 0) >= MAX_REGION_RETRIES for job in batch
        ):
            for job in list(batch):
                self._fail(job, f"{self.spec.name} báo hạn chế khu vực: \"{text}\"")
            self._schedule_next()
            return True
        self._log(
            "WARN",
            f"{self.spec.name}: tài khoản bị hạn chế tạo video theo quốc gia/khu vực khi tạo {ids} (\"{text}\"). "
            "Đưa về hàng đợi, đổi tài khoản khác.",
        )
        for job in batch:
            self._region_retries[job.asset_id] = self._region_retries.get(job.asset_id, 0) + 1
            job.status = JOB_PENDING
            job.started_at = 0.0
            job.allow_resubmit = self._batch_resubmit.get(id(job), False)
        self._batch = []
        if not self.stopping:
            self._queue[:0] = batch
        for job in batch:
            self.job_changed.emit(job)
        self._chat_sent = -1
        self.on_region_blocked()
        self._schedule_next()
        return True

    def _broken_after_reloads(self, busy: bool, videos: list[dict[str, Any]]) -> bool:
        """Đã tải lại đủ lần mà Muse rảnh, có thẻ video nhưng thẻ nào chưa đọc được cũng vẫn đứng yên:
        thẻ không thời lượng + trình xem quay mãi = file hỏng phía Muse (gặp 2026-12-11). Không chờ tới hết giờ batch."""
        return (
            not busy
            and bool(videos)
            and self._stale_reloads >= MAX_STALE_RELOADS
            and time.time() - self._state_since >= STALE_RELOAD_SECONDS
        )

    def _reload_if_stale(self) -> bool:
        """Trạng thái poll đứng yên quá STALE_RELOAD_SECONDS: tải lại đoạn chat (trang live có thể đã ngừng cập nhật)."""
        if self._stale_reloads >= MAX_STALE_RELOADS or time.time() - self._state_since < STALE_RELOAD_SECONDS:
            return False
        reload_chat = getattr(self.client, "reload_chat", None)
        if reload_chat is None or not reload_chat():
            return False
        self._stale_reloads += 1
        self._state_since = time.time()
        self._settle_sig = ""
        self._settle_count = 0
        self._log(
            "WARN",
            f"{self.spec.name} không đổi trạng thái {STALE_RELOAD_SECONDS // 60} phút cho batch {self._batch_ids()}: "
            f"tải lại đoạn chat để đọc kết quả (lần {self._stale_reloads}/{MAX_STALE_RELOADS}).",
        )
        return True

    def _resend_stuck(self, batch: list[VideoJob], state: str) -> None:
        """Muse không phản hồi tin vừa gửi: đưa batch về đầu hàng đợi, mở đoạn chat mới rồi gửi lại."""
        ids = self._batch_ids()
        self._stuck_retries += 1
        if self._stuck_retries > MAX_STUCK_RETRIES:
            name = self.spec.name
            message = (
                f"{name} không nhận tin sau {MAX_STUCK_RETRIES + 1} lần gửi ({ids}). "
                f"Kiểm tra kết nối/đăng nhập ở tab Đăng nhập {name} rồi bấm Bắt đầu tạo lại."
            )
            for job in list(batch):
                self._fail(job, message)
            self._give_up(message)
            return
        self._log(
            "WARN",
            f"{self.spec.name} chưa phản hồi batch {ids} sau {SEND_STUCK_SECONDS}s (tin có thể kẹt \"Vẫn đang gửi\"). "
            f"Mở đoạn chat mới và gửi lại (lần {self._stuck_retries}/{MAX_STUCK_RETRIES}).",
        )
        self._diag(f"tin kẹt: {state}")
        for job in batch:
            job.status = JOB_PENDING
            job.started_at = 0.0
            job.allow_resubmit = self._batch_resubmit.get(id(job), False)
        self._batch = []
        if not self.stopping:
            self._queue[:0] = batch
        for job in batch:
            self.job_changed.emit(job)
        # Đoạn chat hiện tại có tin kẹt: không gửi tiếp vào đó.
        self._chat_sent = -1
        self._schedule_next()

    def _requeue_for_quota(self, batch: list[VideoJob]) -> bool:
        """Muse báo hết hạn mức thay vì trả video: đưa batch về đầu hàng đợi; lần gửi sau kiểm tra hạn mức/đổi tài khoản."""
        if not QUOTA_REPLY_RE.search(self._last_reply) or self._quota_retries >= MAX_QUOTA_RETRIES:
            return False
        self._quota_retries += 1
        ids = self._batch_ids()
        self._log("WARN", f"{self.spec.name} báo hết hạn mức khi tạo {ids}: \"{self._last_reply[:160]}\". Kiểm tra hạn mức rồi gửi lại.")
        for job in batch:
            job.status = JOB_PENDING
            job.started_at = 0.0
            job.allow_resubmit = self._batch_resubmit.get(id(job), False)
        self._batch = []
        if not self.stopping:
            self._queue[:0] = batch
        for job in batch:
            self.job_changed.emit(job)
        self._chat_sent = -1
        self._schedule_next()
        return True

    def _requeue_empty(self, batch: list[VideoJob], notes: list[str]) -> bool:
        """Cả batch không có video mà không phải bị từ chối nội dung: đưa về hàng đợi, báo tài khoản tạm lỗi."""
        if self.on_unavailable is None or any(POLICY_NOTE_RE.search(note or "") for note in notes):
            return False
        if any(self._empty_retries.get(job.asset_id, 0) >= MAX_EMPTY_RETRIES for job in batch):
            return False
        for job in batch:
            self._empty_retries[job.asset_id] = self._empty_retries.get(job.asset_id, 0) + 1
        ids = self._batch_ids()
        tries = max(self._empty_retries[job.asset_id] for job in batch)
        self._log(
            "WARN",
            f"{self.spec.name} không trả video nào cho batch {ids} (\"{self._last_reply[:120]}\"). "
            f"Đưa về hàng đợi để tạo lại (lần {tries}/{MAX_EMPTY_RETRIES}).",
        )
        for job in batch:
            job.status = JOB_PENDING
            job.started_at = 0.0
            job.allow_resubmit = self._batch_resubmit.get(id(job), False)
        self._batch = []
        if not self.stopping:
            self._queue[:0] = batch
        for job in batch:
            self.job_changed.emit(job)
        self._chat_sent = -1
        self.on_unavailable()
        self._schedule_next()
        return True

    def _resolve_single(self, job: VideoJob, videos: list[dict[str, Any]], settled: bool) -> None:
        """1 prompt/tin: lấy video đầu tiên đã có dữ liệu; Muse trả lời xong mà không có video thì báo lỗi ngay."""
        ready = [v for v in videos if v.get("has_src")]
        if ready:
            if len(videos) > 1:
                self._log("WARN", f"{job.asset_id}: {self.spec.name} trả {len(videos)} video, lấy video đầu tiên.")
            self._queue_download(job, int(ready[0]["video"]), str(ready[0].get("label") or ""))
            self._download_next()
            return
        if settled and self._last_reply:
            if VIDEO_LIMIT_RE.search(self._last_reply) and self._requeue_video_limit([job]):
                self._schedule_next()
                return
            if self._requeue_for_quota([job]) or self._requeue_empty([job], [self._last_reply]):
                return
            self._fail(job, f"{self.spec.name} trả lời nhưng không có video: \"{self._last_reply[:300]}\"")
            self._schedule_next()

    def _resolve_batch(self, batch: list[VideoJob], match: dict[str, dict[str, Any]]) -> None:
        seconds = int(time.time() - self._batch_started)
        name = self.spec.name
        self._log("INFO", f"{name} trả lời batch {self._batch_ids()} sau {seconds}s.")
        self._diag(f"ghép video batch: {compact(match)}")
        no_video = not any(match[job.asset_id]["video"] is not None for job in batch)
        # Hết lượt video 24 giờ: theo chữ của từng mã, hoặc cả câu trả lời khi không mã nào có video.
        limited = [
            job for job in batch
            if match[job.asset_id]["video"] is None and VIDEO_LIMIT_RE.search(match[job.asset_id]["note"] or "")
        ]
        if VIDEO_LIMIT_RE.search(self._last_reply):
            # Muse báo hết lượt là dừng cả batch: mọi mã chưa có video đều do tài khoản, không chỉ mã có chữ "giới hạn"
            # ngay cạnh (17/12/2026: "[B006_A011] [B006_A012] [B007_A014] | Bạn đã đạt giới hạn..." → 2 mã bị báo lỗi oan).
            limited = [job for job in batch if match[job.asset_id]["video"] is None]
        if limited and self._requeue_video_limit(limited):
            if not self._batch:
                self._schedule_next()
                return
            batch = [job for job in batch if job in self._batch]
            no_video = False
        if no_video:
            if self._requeue_for_quota(batch) or self._requeue_empty(batch, [match[job.asset_id]["note"] for job in batch]):
                return
        quota_jobs: list[VideoJob] = []
        for job in list(batch):
            slot = match[job.asset_id]
            if slot["video"] is not None and slot["has_src"]:
                self._queue_download(job, int(slot["video"]), "")
                continue
            if slot["note"] and not slot["conflict"] and self.spec.is_quota(slot["note"]):
                quota_jobs.append(job)
                continue
            if slot["conflict"]:
                reason = f"Không chắc video nào thuộc {job.asset_id}: {slot['conflict']}"
            elif slot["video"] is not None:
                reason = (
                    f"{name} có thẻ video cho {job.asset_id} nhưng file không mở được (không thời lượng, "
                    f"trình xem không tải) — video hỏng phía {name}, chạy lại để tạo mới."
                )
            elif slot["note"]:
                reason = f"{name} báo: {slot['note'][:300]}"
            else:
                reason = f"{name} không trả video cho {job.asset_id}. {name} trả lời: \"{self._last_reply[:200]}\""
            self._fail(job, reason)
        if quota_jobs:
            self._requeue_quota_jobs(quota_jobs)
        self._download_next()

    def _handle_limit_early(self, batch: list[VideoJob], texts: list[str]) -> bool:
        """Muse vừa báo tài khoản hết lượt video (chưa có thẻ video nào): trả batch về hàng đợi, đổi tài khoản ngay,
        không chờ câu trả lời đứng yên (tiết kiệm ~30-70 s mỗi tài khoản hết lượt)."""
        if not any(VIDEO_LIMIT_RE.search(t) for t in texts):
            return False
        self._log("INFO", f"{self.spec.name} báo hết lượt video ngay khi tạo {self._batch_ids()}: đổi tài khoản, không chờ trả lời xong.")
        if not self._requeue_video_limit(list(batch)):
            return False
        self._schedule_next()
        return True

    def _requeue_video_limit(self, jobs: list[VideoJob]) -> bool:
        """Tài khoản hết lượt video 24 giờ: đưa các prompt này về đầu hàng đợi, báo đổi tài khoản.

        False khi không có bộ quản lý tài khoản hoặc prompt đã bị trả về quá nhiều lần (để báo lỗi như thường).
        """
        if self.on_video_limit is None:
            return False
        if any(self._limit_retries.get(job.asset_id, 0) >= MAX_LIMIT_RETRIES for job in jobs):
            return False
        for job in jobs:
            self._limit_retries[job.asset_id] = self._limit_retries.get(job.asset_id, 0) + 1
            job.status = JOB_PENDING
            job.started_at = 0.0
            job.allow_resubmit = self._batch_resubmit.get(id(job), False)
            if job in self._batch:
                self._batch.remove(job)
        ids = ", ".join(job.asset_id for job in jobs)
        weekly = bool(WEEKLY_LIMIT_RE.search(self._last_reply))
        kind = "hết lượt video tuần" if weekly else "hết lượt video/ảnh 24 giờ"
        self._log("WARN", f"{self.spec.name}: tài khoản {kind} khi tạo {ids}. Đưa về hàng đợi, đổi tài khoản khác.")
        if not self.stopping:
            self._queue[:0] = jobs
        for job in jobs:
            self.job_changed.emit(job)
        self._chat_sent = -1
        self.on_video_limit(weekly)
        return True

    def _requeue_quota_jobs(self, jobs: list[VideoJob]) -> None:
        """Trang ghi "hết quota" cho các mã này: đưa về đầu hàng đợi, báo bộ quản lý tài khoản để đổi tài khoản."""
        ids = ", ".join(job.asset_id for job in jobs)
        self._quota_retries += 1
        if self._quota_retries > MAX_QUOTA_RETRIES:
            for job in jobs:
                self._fail(job, f"{self.spec.name} báo hết quota nhiều lần liên tiếp mà không đổi được tài khoản.")
            return
        self._log("WARN", f"{self.spec.name} hết quota khi tạo {ids}: đưa về hàng đợi để tạo lại.")
        for job in jobs:
            job.status = JOB_PENDING
            job.started_at = 0.0
            job.allow_resubmit = self._batch_resubmit.get(id(job), False)
            if job in self._batch:
                self._batch.remove(job)
        if not self.stopping:
            self._queue[:0] = jobs
        for job in jobs:
            self.job_changed.emit(job)
        self._chat_sent = -1
        if self.on_quota is not None:
            self.on_quota()

    # ---------- tải video ----------

    def _queue_download(self, job: VideoJob, index: int, label: str) -> None:
        job.status = JOB_DOWNLOADING
        job.media = {"label": label} if label else {}
        self._downloads.append((job, index))
        seconds = int(time.time() - job.started_at)
        self._log("INFO", f"{self.spec.name} tạo xong {job.asset_id} sau {seconds}s, đang tải về.")
        self.job_changed.emit(job)

    def _download_next(self) -> None:
        if self._downloading:
            return
        if not self._downloads:
            if not self._batch:
                self._schedule_next()
            return
        job, index = self._downloads.pop(0)
        self._downloading = True
        self.client.download_video(
            self._key, index, lambda payload, err, info, job=job, index=index: self._on_downloaded(job, payload, err, info, index),
            asset_id=job.asset_id,
        )

    @_guarded
    def _on_downloaded(
        self, job: VideoJob, payload: bytes | None, error: str, info: dict[str, Any], index: int = 0
    ) -> None:
        self._downloading = False
        try:
            if job in self._batch and not self._wait_viewer(job, index, error):
                self._save_video(job, payload, error, info)
        finally:
            self._download_next()

    def _wait_viewer(self, job: VideoJob, index: int, error: str) -> bool:
        """Trình xem chưa hiện video (Muse còn xử lý file): hẹn giờ tải lại đoạn chat rồi tải lại, không báo lỗi ngay."""
        if "không hiện video" not in (error or "") or self.stopping:
            return False
        n = self._viewer_retries.get(job.asset_id, 0)
        if n >= len(VIEWER_RETRY_DELAYS_S):
            return False
        self._viewer_retries[job.asset_id] = n + 1
        delay = VIEWER_RETRY_DELAYS_S[n]
        self._viewer_waiting += 1
        self._log(
            "WARN",
            f"{self.spec.name}: {job.asset_id} chưa hiện trong trình xem Muse (file còn đang xử lý) — "
            f"chờ {delay}s rồi tải lại đoạn chat và tải lại (lần {n + 1}/{len(VIEWER_RETRY_DELAYS_S)}).",
        )
        QTimer.singleShot(delay * 1000, lambda job=job, index=index: self._viewer_reload(job, index))
        return True

    @_guarded
    def _viewer_reload(self, job: VideoJob, index: int) -> None:
        if job not in self._batch or not self.running:
            self._viewer_waiting = max(0, self._viewer_waiting - 1)
            self._finish_if_idle()
            return
        reload_chat = getattr(self.client, "reload_chat", None)
        if reload_chat is not None and not self._downloading:
            reload_chat()
        QTimer.singleShot(20_000, lambda job=job, index=index: self._viewer_requeue(job, index))

    @_guarded
    def _viewer_requeue(self, job: VideoJob, index: int) -> None:
        self._viewer_waiting = max(0, self._viewer_waiting - 1)
        if job not in self._batch or not self.running:
            self._finish_if_idle()
            return
        self._downloads.append((job, index))
        self._download_next()

    def _save_video(self, job: VideoJob, payload: bytes | None, error: str, info: dict[str, Any]) -> None:
        self._diag(f"download {job.asset_id}: error={error!r} bytes={len(payload or b'')} info={compact(info)}")
        if error or not payload:
            self._fail(job, f"Không tải được video: {error or 'rỗng'}")
            return
        mp4 = inspect_mp4(payload)
        if not mp4.get("ok"):
            self._fail(job, f"File video {self.spec.name} trả về không hợp lệ")
            return
        expected = frame_size()
        if (mp4.get("width"), mp4.get("height")) != expected:
            self._log("WARN", f"{job.asset_id}: kích thước {mp4.get('width')}×{mp4.get('height')} khác chuẩn {expected[0]}×{expected[1]}.")
        assert self.csv_path is not None
        ext = MIME_EXT.get(str(info.get("mime") or ""), "mp4")
        out_path = video_path_for(self.csv_path, job.asset_id, ext)
        try:
            out_path.parent.mkdir(parents=True, exist_ok=True)
            tmp_path = out_path.with_name(out_path.name + ".part")
            tmp_path.write_bytes(payload)
            tmp_path.replace(out_path)
        except OSError as exc:
            self._fail(job, f"Không ghi được file video: {exc}")
            return
        job.path = str(out_path)
        job.media.update(
            label=info.get("label") or job.media.get("label"),
            width=mp4.get("width"), height=mp4.get("height"), duration=mp4.get("duration"), bytes=len(payload),
        )
        try:
            update_beat_asset_usage(
                self.csv_path, row_number=job.row_number, asset_id=job.asset_id, provider=self.spec.provider, path=job.path,
            )
        except (OSError, ValueError) as exc:
            self._log("WARN", f"Đã lưu {out_path.name} nhưng không ghi được CSV: {exc}")
        job.status = JOB_DONE
        job.finished_at = time.time()
        if job in self._batch:
            self._batch.remove(job)
            self._sync_inflight()
        self._quota_retries = 0
        self.job_changed.emit(job)
        self.video_saved.emit()
        self._log(
            "SUCCESS",
            f"Xong {job.asset_id} ({self.spec.name}) · {mp4.get('width')}×{mp4.get('height')} · {mp4.get('duration')}s · "
            f"{round(len(payload) / 1_048_576, 1)} MB",
        )

    # ---------- khôi phục sau khi app tắt đột ngột ----------

    def account_id(self) -> str:
        """Tài khoản luồng này đang dùng (bộ quản lý tài khoản gắn qua account_gate); "" khi không có."""
        manager = getattr(self.account_gate, "__self__", None)
        return str(getattr(manager, "current_id", "") or "")

    def _sync_inflight(self) -> None:
        """Ghi ra đĩa batch đã gửi mà chưa tải về (đoạn chat + mã), xoá khi batch xong.

        App crash giữa chừng thì lần Bắt đầu tạo sau mở lại đúng đoạn chat đó lấy video (recover), không gửi lại.
        """
        if self.csv_path is None:
            return
        chat_url = str(getattr(self.client, "chat_url", "") or "")
        record: dict[str, Any] | None = None
        if self._batch and self._sent and chat_url and not chat_url.rstrip("/").endswith("/new"):
            record = {
                "chat_url": chat_url,
                "key": self._key,
                "batch_mode": self._batch_mode,
                "ids": [job.asset_id for job in self._batch],
                "account_id": self.account_id(),
                "sent_at": self._sent_at,
            }
        sig = json.dumps(record, sort_keys=True) if record else ""
        if sig == self._inflight_sig:
            return
        self._inflight_sig = sig
        try:
            save_chat_inflight(self.csv_path, self.spec.name, record)
        except OSError as exc:
            self._diag(f"không ghi được bản ghi batch đang chờ: {exc!r}")

    def recover(self, record: dict[str, Any], jobs: list[VideoJob]) -> None:
        """Lấy video của batch gửi trước khi app tắt đột ngột: mở lại đoạn chat cũ, tải video đã có.

        `jobs` (chưa có file) đã được bộ điều phối rút khỏi hàng đợi; mã nào không lấy được thì trả về đầu hàng đợi
        để tạo lại như thường. Trong lúc lấy, luồng không gửi tin mới.
        """
        if self.csv_path is None or not jobs or not hasattr(self.client, "open_chat"):
            return
        self._recovering = True
        self._recover_cancelled = False
        self._recover_jobs = list(jobs)
        for job in jobs:
            job.status = JOB_DOWNLOADING
            job.error = ""
            self.job_changed.emit(job)
        ids = ", ".join(job.asset_id for job in jobs)
        self._log(
            "INFO",
            f"{self.spec.name}: lần trước app tắt khi đang chờ {ids} — mở lại đoạn chat cũ để tải video đã tạo, "
            "không gửi lại (không tốn hạn mức).",
        )
        self._diag(f"khôi phục batch: {compact(record)}")
        url = str(record.get("chat_url") or "")
        self.client.open_chat(url, lambda ok, message: self._on_recover_ready(record, jobs, ok, message))

    @_guarded
    def _on_recover_ready(self, record: dict[str, Any], jobs: list[VideoJob], ok: bool, message: str) -> None:
        if not ok or self._recover_cancelled:
            self._recover_done(jobs, f"không mở được đoạn chat cũ ({message})" if not ok else "")
            return
        QTimer.singleShot(RECOVER_POLL_MS, lambda: self._recover_poll(record, jobs, 1, time.time()))

    def _recover_poll(self, record: dict[str, Any], jobs: list[VideoJob], attempt: int, since: float) -> None:
        self.client.poll(
            str(record.get("key") or ""),
            lambda result, error: self._on_recover_poll(record, jobs, attempt, since, result, error),
        )

    @_guarded
    def _on_recover_poll(
        self, record: dict[str, Any], jobs: list[VideoJob], attempt: int, since: float,
        result: dict[str, Any] | None, error: str,
    ) -> None:
        if self._recover_cancelled:
            self._recover_done(jobs, "")
            return
        data = ((result or {}).get("data") or {}) if not error and (result or {}).get("ok") else {}
        seq = [item for item in data.get("seq") or [] if isinstance(item, dict)]
        ready: dict[str, int] = {}
        if record.get("batch_mode"):
            all_ids = [str(i) for i in record.get("ids") or []]
            for job in jobs:
                if job.asset_id not in all_ids:
                    all_ids.append(job.asset_id)
            match = self.spec.match(seq, all_ids)
            for job in jobs:
                slot = match.get(job.asset_id) or {}
                if slot.get("video") is not None and slot.get("has_src") and not slot.get("conflict"):
                    ready[job.asset_id] = int(slot["video"])
        else:
            video = next((item for item in seq if "video" in item and item.get("has_src")), None)
            if video is not None:
                ready[jobs[0].asset_id] = int(video["video"])
        busy = bool(data.get("busy"))
        waiting = len(ready) < len(jobs) and (
            attempt < RECOVER_POLLS or (busy and time.time() - since < RECOVER_BUSY_SEC)
        )
        if waiting:
            QTimer.singleShot(RECOVER_POLL_MS, lambda: self._recover_poll(record, jobs, attempt + 1, since))
            return
        self._diag(f"khôi phục: đoạn chat có video cho {sorted(ready)} / {[j.asset_id for j in jobs]}")
        found = [job for job in jobs if job.asset_id in ready]
        missing = [job for job in jobs if job.asset_id not in ready]
        self._recover_download(str(record.get("key") or ""), found, ready, missing)

    def _recover_download(
        self, key: str, todo: list[VideoJob], ready: dict[str, int], missing: list[VideoJob]
    ) -> None:
        if not todo or self._recover_cancelled:
            self._recover_done(missing + todo, "")
            return
        job, rest = todo[0], todo[1:]

        def on_downloaded(payload: bytes | None, error: str, info: dict[str, Any]) -> None:
            self._on_recover_downloaded(key, job, rest, ready, missing, payload, error, info)

        self.client.download_video(key, ready[job.asset_id], on_downloaded, asset_id=job.asset_id)

    @_guarded
    def _on_recover_downloaded(
        self, key: str, job: VideoJob, rest: list[VideoJob], ready: dict[str, int], missing: list[VideoJob],
        payload: bytes | None, error: str, info: dict[str, Any],
    ) -> None:
        try:
            if error or not payload or not inspect_mp4(payload).get("ok"):
                self._diag(f"khôi phục {job.asset_id}: tải lỗi error={error!r} bytes={len(payload or b'')}")
                missing.append(job)
            else:
                self._save_video(job, payload, "", info)
        finally:
            self._recover_download(key, rest, ready, missing)

    def _recover_done(self, leftover: list[VideoJob], reason: str) -> None:
        self._recovering = False
        self._recover_jobs = []
        cancelled = self._recover_cancelled
        self._recover_cancelled = False
        if leftover:
            ids = ", ".join(job.asset_id for job in leftover)
            why = f" ({reason})" if reason else ""
            self._log("WARN", f"{self.spec.name}: không lấy lại được {ids} từ đoạn chat cũ{why} — đưa về hàng đợi để tạo lại.")
            for job in leftover:
                job.status = JOB_PENDING
                job.started_at = 0.0
            if not cancelled:
                self._queue[:0] = leftover
            for job in leftover:
                self.job_changed.emit(job)
        else:
            self._log("INFO", f"{self.spec.name}: đã lấy lại đủ video từ đoạn chat cũ.")
        # Đoạn chat cũ không dùng để gửi tiếp.
        self._chat_sent = -1
        if self.running:
            self._next()
        elif not cancelled and self._queue:
            self.resume()

    # ---------- trạng thái ----------

    def _batch_ids(self) -> str:
        return ", ".join(job.asset_id for job in self._batch)

    def _schedule_next(self) -> None:
        self._sync_inflight()
        if self.stopping or not self._queue:
            self._finish_if_idle()
            return
        self._next_timer.start(self.spec.rest_ms)

    def _fail(self, job: VideoJob, message: str) -> None:
        job.status = JOB_ERROR
        job.error = message
        job.finished_at = time.time()
        if job in self._batch:
            self._batch.remove(job)
            self._sync_inflight()
        self.job_changed.emit(job)
        self._log("ERROR", f"Lỗi {job.asset_id}: {message}")

    def _finish_if_idle(self) -> None:
        if not self.running or self._batch or self._recovering:
            return
        if self._queue and not self.stopping:
            return
        self.running = False
        self.stopping = False
        self._poll_timer.stop()
        self._next_timer.stop()
        self._release_lock()
        self._log("INFO", f"Đã dừng tạo video {self.spec.name}.")
        self.running_changed.emit(False)

    def _release_lock(self) -> None:
        if self._lock_held and self.csv_path is not None:
            try:
                release_run_lock(self.csv_path, self._lock_owner)
            except OSError as exc:
                self._diag(f"không xóa được khóa CSV: {exc!r}")
        self._lock_held = False

    def _log(self, level: str, message: str) -> None:
        self.logger.write(level, message)
        self.log_message.emit(level, message)

    def _diag(self, message: str) -> None:
        self.logger.write("DIAG", message)
