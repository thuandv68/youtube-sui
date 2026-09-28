"""Domain model cho tạo video VEO3 qua Google Flow."""

from __future__ import annotations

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
    """Thông số một model video của Flow SDK (gói Pro, kiểm chứng 2026-09-28)."""

    display_name: str
    short_name: str
    durations: tuple[int, ...]
    resolutions: tuple[str, ...]
    # Credit theo (resolution, duration). Theo AI Flow; dùng để ước tính, không phải số trừ thật.
    credits: dict[tuple[str, int], int]
    # Thời gian tạo trung bình (giây) để ước tính % tiến trình.
    expected_seconds: int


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
        expected_seconds=45,
    ),
    ModelSpec(
        display_name="Veo 3.1 - Lite",
        short_name="Lite",
        durations=(8,),
        resolutions=("720p",),
        credits={("720p", 8): 10},
        expected_seconds=60,
    ),
    ModelSpec(
        display_name="Veo 3.1 - Fast",
        short_name="Fast",
        durations=(8,),
        resolutions=("720p",),
        credits={("720p", 8): 20},
        expected_seconds=75,
    ),
    ModelSpec(
        display_name="Veo 3.1 - Quality",
        short_name="Quality",
        durations=(8,),
        resolutions=("720p",),
        credits={("720p", 8): 100},
        expected_seconds=150,
    ),
)

ASPECT_RATIOS = ("16:9", "9:16")
MAX_CONCURRENCY = 3


def model_spec(display_name: str) -> ModelSpec:
    """Trả spec theo tên model; tên lạ thì dùng model đầu tiên."""
    for spec in MODEL_SPECS:
        if spec.display_name == display_name:
            return spec
    return MODEL_SPECS[0]


@dataclass
class VideoSettings:
    """Cấu hình tạo video người dùng chọn trên trang VEO3."""

    model: str = "Veo 3.1 - Lite"
    aspect_ratio: str = "16:9"
    resolution: str = "720p"
    duration: int = 8
    concurrency: int = 2

    def normalized(self) -> "VideoSettings":
        """Ép các giá trị về tổ hợp model hỗ trợ."""
        spec = model_spec(self.model)
        resolution = self.resolution if self.resolution in spec.resolutions else spec.resolutions[-1]
        duration = int(self.duration) if int(self.duration or 0) in spec.durations else spec.durations[-1]
        aspect = self.aspect_ratio if self.aspect_ratio in ASPECT_RATIOS else ASPECT_RATIOS[0]
        concurrency = max(1, min(MAX_CONCURRENCY, int(self.concurrency or 1)))
        return VideoSettings(spec.display_name, aspect, resolution, duration, concurrency)

    def credit_per_video(self) -> int:
        spec = model_spec(self.model)
        return spec.credits.get((self.resolution, int(self.duration)), 0)

    def generate_options(self, prompt: str) -> dict[str, object]:
        """Options truyền nguyên vẹn vào Flow.generate.video qua bridge."""
        return {
            "prompt": prompt,
            "modelDisplayName": self.model,
            "aspectRatio": self.aspect_ratio,
            "resolution": self.resolution,
            "durationSeconds": int(self.duration),
        }

    def label(self) -> str:
        return f"{model_spec(self.model).short_name} · {self.resolution}"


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
    bridge_job_id: str = ""
    started_at: float = 0.0
    finished_at: float = 0.0
    expected_seconds: int = 60
    label: str = ""
    media: dict[str, object] = field(default_factory=dict)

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
    """Rút gọn lỗi SDK thành lý do dễ hiểu; message gốc vẫn được lưu nguyên văn."""
    text = str(message or "").lower()
    if "credit" in text:
        return "Không đủ credit"
    if "policy" in text or "safety" in text or "blocked" in text:
        return "Prompt bị từ chối"
    if "1080p" in text or "resolution" in text:
        return "Độ phân giải không hỗ trợ"
    if "duration" in text:
        return "Thời lượng không hỗ trợ"
    if "quota" in text or "rate" in text or "429" in text:
        return "Flow đang giới hạn tốc độ"
    return "Flow báo lỗi"
