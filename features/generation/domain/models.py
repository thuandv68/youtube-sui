"""Domain model cho tạo video VEO3 (Google Flow), độc lập với cơ chế gửi job."""

from __future__ import annotations

import re
from dataclasses import dataclass, field


JOB_PENDING = "pending"
JOB_GENERATING = "generating"
JOB_DOWNLOADING = "downloading"
JOB_DONE = "done"
JOB_ERROR = "error"

ACTIVE_JOB_STATUSES = {JOB_GENERATING, JOB_DOWNLOADING}

# Giá trị ghi vào cột `provider` của CSV cho video tạo bằng Flow.
OUTPUT_PROVIDER = "google_flow"


@dataclass(frozen=True)
class ModelSpec:
    """Thông số một model video của Flow (gói Pro, kiểm chứng qua Flow SDK 2026-09-28)."""

    display_name: str
    short_name: str
    durations: tuple[int, ...]
    resolutions: tuple[str, ...]
    # Credit theo (resolution, duration). Theo AI Flow; dùng để ước tính, không phải số trừ thật.
    credits: dict[tuple[str, int], int]
    # Thời gian tạo trung bình (giây) để ước tính % tiến trình: Flow không trả % thật.
    expected_seconds: int
    # Quá thời gian này thì báo lỗi "Quá thời gian" nhưng vẫn nghe kết quả trả muộn.
    # Flow SDK không tự timeout (AI Flow 2026-09-28: Omni 1–2 phút, Lite/Fast 2–4 phút, Quality 5–10 phút).
    timeout_seconds: int


MODEL_SPECS: tuple[ModelSpec, ...] = (
    ModelSpec(
        display_name="Omni 1.1 Flash",
        short_name="Omni",
        durations=(4, 6, 8, 10),
        resolutions=("360p", "720p"),
        credits={
            ("360p", 4): 4, ("360p", 6): 5, ("360p", 8): 6, ("360p", 10): 7,
            ("720p", 4): 7, ("720p", 6): 10, ("720p", 8): 12, ("720p", 10): 15,
        },
        expected_seconds=60,
        timeout_seconds=5 * 60,
    ),
    ModelSpec(
        display_name="Veo 3.1 - Lite",
        short_name="Lite",
        durations=(8,),
        resolutions=("720p",),
        credits={("720p", 8): 10},
        expected_seconds=150,
        timeout_seconds=8 * 60,
    ),
    ModelSpec(
        display_name="Veo 3.1 - Fast",
        short_name="Fast",
        durations=(8,),
        resolutions=("720p",),
        credits={("720p", 8): 20},
        expected_seconds=180,
        timeout_seconds=8 * 60,
    ),
    ModelSpec(
        display_name="Veo 3.1 - Quality",
        short_name="Quality",
        durations=(8,),
        resolutions=("720p",),
        credits={("720p", 8): 100},
        expected_seconds=420,
        timeout_seconds=15 * 60,
    ),
)

# Cố định theo yêu cầu dùng thực tế: 16:9, 720p (mức cao nhất SDK tải được), 1 luồng.
ASPECT_RATIO = "16:9"
RESOLUTION = "720p"
CONCURRENCY = 1
DEFAULT_DURATION = 8
MAX_DELAY_SEC = 600


def model_spec(display_name: str) -> ModelSpec:
    """Trả spec theo tên model; tên lạ thì dùng model đầu tiên."""
    for spec in MODEL_SPECS:
        if spec.display_name == display_name:
            return spec
    return MODEL_SPECS[0]


def expected_frame_size(aspect_ratio: str = ASPECT_RATIO, resolution: str = RESOLUTION) -> tuple[int, int]:
    """Kích thước file đúng chuẩn (đã kiểm chứng: 720p 16:9 → 1280×720, 360p 9:16 → 360×640)."""
    short = 720 if resolution == "720p" else 360
    long = short * 16 // 9
    return (long, short) if aspect_ratio == "16:9" else (short, long)


@dataclass
class VideoSettings:
    """Cấu hình tạo video người dùng chọn trên trang VEO3."""

    model: str = "Veo 3.1 - Lite"
    duration: int = DEFAULT_DURATION
    # Nghỉ ngẫu nhiên (giây, số nguyên) giữa hai lần gửi video.
    delay_min: int = 10
    delay_max: int = 20

    aspect_ratio = ASPECT_RATIO
    resolution = RESOLUTION
    concurrency = CONCURRENCY

    def normalized(self) -> "VideoSettings":
        """Ép các giá trị về tổ hợp model hỗ trợ."""
        spec = model_spec(self.model)
        duration = int(self.duration or 0)
        if duration not in spec.durations:
            duration = DEFAULT_DURATION if DEFAULT_DURATION in spec.durations else spec.durations[-1]
        low = max(0, min(MAX_DELAY_SEC, int(self.delay_min or 0)))
        high = max(0, min(MAX_DELAY_SEC, int(self.delay_max or 0)))
        low, high = min(low, high), max(low, high)
        return VideoSettings(spec.display_name, duration, low, high)

    def credit_per_video(self) -> int:
        spec = model_spec(self.model)
        return spec.credits.get((self.resolution, int(self.duration)), 0)

    def generate_options(self, prompt: str) -> dict[str, object]:
        """Options gửi cho backend tạo video (tên khóa theo Flow.generate.video)."""
        return {
            "prompt": prompt,
            "modelDisplayName": self.model,
            "aspectRatio": self.aspect_ratio,
            "resolution": self.resolution,
            "durationSeconds": int(self.duration),
        }

    def label(self) -> str:
        return f"{model_spec(self.model).short_name} · {self.duration}s"


@dataclass
class GenerationFeatures:
    """Công tắc chức năng của trang VEO3 (lưu trong generation_settings.json, khóa `features`).

    Khóa cũ của YTS Bridge (`bridge_pairing`, `auto_reconnect`) bị bỏ qua khi đọc.
    """

    # Lưu hàng đợi ra file để khôi phục sau khi app bị đóng/crash.
    queue_persistence: bool = True
    # Flow từ chối ("bất thường"/không trả video/giới hạn tốc độ): tự nghỉ tăng dần rồi thử 1 video,
    # thay vì dừng hàng đợi.
    auto_cooldown: bool = True
    # Chế độ test: dùng backend giả lập (features/generation/testing), không gọi Flow, video là file mp4 giả.
    mock_backend: bool = False

    @classmethod
    def from_dict(cls, data: object) -> "GenerationFeatures":
        values = dict(data) if isinstance(data, dict) else {}
        # Trước 2026-10-01 khóa này tên là `mock_bridge`.
        if "mock_backend" not in values and "mock_bridge" in values:
            values["mock_backend"] = values["mock_bridge"]
        return cls(**{name: bool(values[name]) for name in cls.__dataclass_fields__ if name in values})


@dataclass
class VideoJob:
    """Một dòng item_type=veo3 trong CSV và trạng thái tạo video của nó."""

    index: int
    row_number: int
    asset_id: str
    prompt: str
    status: str = JOB_PENDING
    path: str = ""
    error: str = ""
    backend_job_id: str = ""
    started_at: float = 0.0
    finished_at: float = 0.0
    expected_seconds: int = 60
    label: str = ""
    media: dict[str, object] = field(default_factory=dict)
    # Người dùng đã xác nhận tạo lại dù asset còn trong file inflight (có thể đã có video trên Flow).
    allow_resubmit: bool = False

    @property
    def is_active(self) -> bool:
        return self.status in ACTIVE_JOB_STATUSES

    def progress(self, now: float) -> int:
        """% ước tính theo thời gian: Flow không trả % thật, giữ tối đa 95% đến khi xong."""
        if self.status in {JOB_DONE, JOB_DOWNLOADING}:
            return 100
        if self.status != JOB_GENERATING or not self.started_at:
            return 0
        elapsed = max(0.0, now - self.started_at)
        return min(95, int(elapsed * 100 / max(1, self.expected_seconds)))


def estimate_credits(job_count: int, settings: VideoSettings) -> int:
    return max(0, job_count) * settings.credit_per_video()


def classify_error(message: str) -> str:
    """Rút gọn lỗi SDK thành lý do dễ hiểu; message gốc vẫn được lưu nguyên văn.

    Theo AI Flow: SafetyError "Content violates safety policies", "Insufficient credits…",
    "Unusual activity detected", ServerError "Internal server error"/"Service unavailable".
    Message thật có thể là mã rút gọn (vd. mk`Flow.generate.video()`1080p) nên so theo từ khóa.
    """
    text = str(message or "").lower()
    if "credit" in text:
        return "Không đủ credit"
    # Gặp thật 2026-09-28 (Ultra, Veo Lite): Flow từ chối ~1s sau khi gửi, không có video.
    if "expected object response with media" in text:
        return "Flow không trả video"
    if "unusual" in text or "suspicious" in text or "bất thường" in text or "captcha" in text:
        return "Flow phát hiện bất thường"
    if re.search(r"\bquota\b|\brate[ _-]?limit|\b429\b|too many", text):
        return "Flow đang giới hạn tốc độ"
    if "policy" in text or "safety" in text or "blocked" in text or "violat" in text:
        return "Prompt bị từ chối"
    if "1080p" in text or "resolution" in text:
        return "Độ phân giải không hỗ trợ"
    if "duration" in text:
        return "Thời lượng không hỗ trợ"
    if re.search(r"server|unavailable|\b50[0-4]\b", text):
        return "Máy chủ Flow lỗi"
    return "Flow báo lỗi"


# Flow từ chối vì tạo quá nhanh/bất thường: tự nghỉ tăng dần rồi thử lại (nếu bật auto_cooldown).
RECOVERABLE_ERRORS = {"Flow phát hiện bất thường", "Flow đang giới hạn tốc độ", "Flow không trả video"}
# Lỗi mà gửi tiếp chỉ lặp lại lỗi → dừng cả hàng đợi (lỗi phục hồi được mà lặp quá nhiều cũng dừng).
HALTING_ERRORS = {"Không đủ credit"} | RECOVERABLE_ERRORS


def error_halts_queue(reason: str) -> bool:
    return reason in HALTING_ERRORS


def error_is_recoverable(reason: str) -> bool:
    return reason in RECOVERABLE_ERRORS
