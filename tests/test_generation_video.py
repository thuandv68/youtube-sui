from __future__ import annotations

import base64
import csv
import struct
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PySide6.QtCore import QCoreApplication

from features.generation.application import video_runner as runner_module
from features.generation.application.video_runner import LOST_JOB_MESSAGE, VideoRunner, mark_lost_jobs
from features.generation.domain.models import (
    JOB_DONE,
    JOB_ERROR,
    JOB_GENERATING,
    JOB_PENDING,
    VideoJob,
    VideoSettings,
    classify_error,
    estimate_credits,
)
from features.generation.domain.mp4_probe import inspect_mp4
from features.generation.project import job_store
from features.generation.project.csv_loader import VideoCsvError, load_veo3_jobs


def _box(kind: str, body: bytes) -> bytes:
    return struct.pack(">I", 8 + len(body)) + kind.encode("latin-1") + body


def make_mp4(width: int = 1280, height: int = 720, seconds: float = 8.0, audio: bool = True, mdat_size: int = 5000) -> bytes:
    mvhd = _box("mvhd", bytes(12) + struct.pack(">II", 1000, int(seconds * 1000)) + bytes(80))

    def trak(handler: str, w: int, h: int) -> bytes:
        tkhd = _box("tkhd", bytes(76) + struct.pack(">II", w << 16, h << 16))
        hdlr = _box("hdlr", bytes(8) + handler.encode("latin-1") + bytes(13))
        return _box("trak", tkhd + _box("mdia", hdlr))

    moov = mvhd + trak("vide", width, height) + (trak("soun", 0, 0) if audio else b"")
    return _box("ftyp", b"isom" + bytes(4)) + _box("moov", moov) + _box("mdat", bytes(mdat_size))


def write_csv(path: Path, rows: list[dict[str, str]]) -> None:
    fields = ["asset_id", "item_type", "visual_query", "avoid", "provider", "path"]
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for row in rows:
            writer.writerow({name: row.get(name, "") for name in fields})


class FakeBridge:
    """Bridge giả gọi callback đồng bộ; test điều khiển trạng thái job trong tool."""

    def __init__(self, payload: bytes) -> None:
        self.b64 = base64.b64encode(payload).decode("ascii")
        self.ready = True
        self.started: list[tuple[str, dict]] = []
        self.jobs: dict[str, dict] = {}
        self.released: list[str] = []

    def ensure_ready(self, tool_url, callback):
        callback(self.ready, "YTS Bridge v1.1 sẵn sàng" if self.ready else "Chưa đăng nhập Google Flow")

    def start_video(self, job_id, options, callback):
        self.started.append((job_id, options))
        self.jobs[job_id] = {"jobId": job_id, "status": "running", "startedAt": 1000}
        callback({"ok": True, "code": "OK", "message": "Job started"}, "")

    def list_jobs(self, callback):
        callback({"ok": True, "code": "OK", "data": list(self.jobs.values())}, "")

    def read_chunk(self, job_id, offset, length, callback):
        total = len(self.b64)
        callback({"ok": True, "code": "OK", "data": {"chunk": self.b64[offset:offset + length], "offset": offset, "total": total}}, "")

    def release(self, job_id, callback):
        self.released.append(job_id)
        callback({"ok": True, "code": "OK"}, "")

    def finish(self, job_id: str) -> None:
        self.jobs[job_id].update(status="done", finishedAt=41000, mimeType="video/mp4", mediaId="m1", base64Length=len(self.b64))

    def fail(self, job_id: str, message: str) -> None:
        self.jobs[job_id].update(status="error", finishedAt=2000, error={"name": "Error", "message": message})


class ModelTests(unittest.TestCase):
    def test_veo_forces_supported_duration_and_resolution(self) -> None:
        settings = VideoSettings(model="Veo 3.1 - Lite", resolution="360p", duration=4, concurrency=9).normalized()
        self.assertEqual((settings.resolution, settings.duration, settings.concurrency), ("720p", 8, 3))

    def test_omni_keeps_choice_and_estimates_credit(self) -> None:
        settings = VideoSettings(model="Omni 1.1 Flash", resolution="360p", duration=6).normalized()
        self.assertEqual((settings.resolution, settings.duration), ("360p", 6))
        self.assertEqual(estimate_credits(10, settings), 50)
        self.assertEqual(settings.generate_options("p")["modelDisplayName"], "Omni 1.1 Flash")

    def test_progress_is_capped_until_done(self) -> None:
        job = VideoJob(1, 2, "A", "p", status=JOB_GENERATING, started_at=100.0, expected_seconds=40)
        self.assertEqual(job.progress(120.0), 50)
        self.assertEqual(job.progress(1000.0), 95)
        job.status = JOB_DONE
        self.assertEqual(job.progress(1000.0), 100)

    def test_classify_error(self) -> None:
        self.assertEqual(classify_error("Insufficient credits"), "Không đủ credit")
        self.assertEqual(classify_error("mk`Flow.generate.video()`1080p"), "Độ phân giải không hỗ trợ")
        self.assertEqual(classify_error("Policy violation"), "Prompt bị từ chối")


class Mp4ProbeTests(unittest.TestCase):
    def test_reads_size_duration_and_audio(self) -> None:
        info = inspect_mp4(make_mp4(640, 360, 4.011, audio=True))
        self.assertTrue(info["ok"])
        self.assertEqual((info["width"], info["height"], info["has_audio"]), (640, 360, True))
        self.assertAlmostEqual(info["duration"], 4.011, places=3)

    def test_rejects_truncated_file(self) -> None:
        self.assertFalse(inspect_mp4(make_mp4()[:-10])["ok"])
        self.assertFalse(inspect_mp4(b"not a video")["ok"])


class CsvLoaderTests(unittest.TestCase):
    def test_only_veo3_rows_and_existing_path_is_done(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            existing = Path(tmp) / "B2.mp4"
            existing.write_bytes(b"x")
            csv_path = Path(tmp) / "p.csv"
            write_csv(csv_path, [
                {"asset_id": "B1", "item_type": "footage", "visual_query": "stock"},
                {"asset_id": "B2", "item_type": "veo3", "visual_query": "boat", "path": str(existing)},
                {"asset_id": "B3", "item_type": "VEO3", "visual_query": "forest"},
                {"asset_id": "B4", "item_type": "veo3", "visual_query": ""},
            ])
            jobs = load_veo3_jobs(csv_path)
        self.assertEqual([j.asset_id for j in jobs], ["B2", "B3"])
        self.assertEqual([j.index for j in jobs], [1, 2])
        self.assertEqual(jobs[0].status, JOB_DONE)
        self.assertEqual(jobs[1].status, JOB_PENDING)
        self.assertEqual(jobs[1].row_number, 4)

    def test_no_veo3_rows_raises(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            csv_path = Path(tmp) / "p.csv"
            write_csv(csv_path, [{"asset_id": "B1", "item_type": "footage", "visual_query": "x"}])
            with self.assertRaises(VideoCsvError):
                load_veo3_jobs(csv_path)


class VideoRunnerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)
        patcher = mock.patch.object(job_store, "recovery_dir", lambda: root / "recovery")
        patcher.start()
        self.addCleanup(patcher.stop)
        (root / "recovery").mkdir()
        chunk = mock.patch.object(runner_module, "CHUNK_CHARS", 4000)
        chunk.start()
        self.addCleanup(chunk.stop)
        self.csv_path = root / "proj" / "script.csv"
        self.csv_path.parent.mkdir()
        write_csv(self.csv_path, [
            {"asset_id": "A1", "item_type": "veo3", "visual_query": "boat"},
            {"asset_id": "A2", "item_type": "veo3", "visual_query": "forest"},
            {"asset_id": "A3", "item_type": "veo3", "visual_query": "city"},
        ])
        self.jobs = load_veo3_jobs(self.csv_path)
        self.bridge = FakeBridge(make_mp4(mdat_size=9000))
        self.runner = VideoRunner(self.bridge)
        self.runner.set_project(self.csv_path)
        self.settings = VideoSettings(model="Omni 1.1 Flash", resolution="720p", duration=4, concurrency=2)

    def _csv_rows(self) -> dict[str, dict[str, str]]:
        with self.csv_path.open(encoding="utf-8-sig", newline="") as handle:
            return {row["asset_id"]: row for row in csv.DictReader(handle)}

    def test_full_flow_respects_concurrency_writes_files_and_csv(self) -> None:
        self.runner.enqueue(self.jobs, self.settings, "url")
        self.assertEqual(len(self.bridge.started), 2)
        self.assertEqual(self.bridge.started[0][1]["prompt"], "boat")
        self.assertEqual(self.bridge.started[0][1]["durationSeconds"], 4)
        self.assertEqual(set(job_store.load_inflight(self.csv_path)), {"A1", "A2"})

        self.bridge.finish(self.bridge.started[0][0])
        self.runner._poll()
        self.assertEqual(self.jobs[0].status, JOB_DONE)
        self.assertEqual(len(self.bridge.started), 3)

        for job_id, _ in self.bridge.started[1:]:
            self.bridge.finish(job_id)
        self.runner._poll()

        self.assertTrue(all(job.status == JOB_DONE for job in self.jobs))
        self.assertFalse(self.runner.running)
        out = self.csv_path.parent / "veo3" / "A2.mp4"
        self.assertTrue(out.is_file())
        self.assertTrue(inspect_mp4(out.read_bytes())["ok"])
        rows = self._csv_rows()
        self.assertEqual(rows["A2"]["provider"], "google_flow")
        self.assertEqual(Path(rows["A2"]["path"]), out)
        self.assertEqual(job_store.load_inflight(self.csv_path), {})
        self.assertEqual(len(self.bridge.released), 3)
        self.assertEqual(self.jobs[0].media["width"], 1280)

    def test_sdk_error_marks_job_and_clears_inflight(self) -> None:
        self.runner.enqueue(self.jobs[:1], self.settings, "url")
        self.bridge.fail(self.bridge.started[0][0], "Policy violation")
        self.runner._poll()
        self.assertEqual(self.jobs[0].status, JOB_ERROR)
        self.assertIn("Prompt bị từ chối", self.jobs[0].error)
        self.assertEqual(job_store.load_inflight(self.csv_path), {})
        self.assertFalse(self.runner.running)

    def test_bridge_not_ready_leaves_jobs_pending(self) -> None:
        self.bridge.ready = False
        self.runner.enqueue(self.jobs, self.settings, "url")
        self.assertEqual(self.bridge.started, [])
        self.assertTrue(all(job.status == JOB_PENDING for job in self.jobs))
        self.assertFalse(self.runner.running)

    def test_stop_waits_for_active_jobs_and_drops_queue(self) -> None:
        self.runner.enqueue(self.jobs, self.settings, "url")
        self.runner.stop()
        self.assertTrue(self.runner.running)
        self.assertEqual(self.jobs[2].status, JOB_PENDING)
        for job_id, _ in self.bridge.started:
            self.bridge.finish(job_id)
        self.runner._poll()
        self.assertFalse(self.runner.running)
        self.assertEqual([j.status for j in self.jobs], [JOB_DONE, JOB_DONE, JOB_PENDING])
        self.assertEqual(len(self.bridge.started), 2)

    def test_page_reset_marks_lost_and_reload_detects_it(self) -> None:
        self.runner.enqueue(self.jobs[:2], self.settings, "url")
        self.runner.on_bridge_reset("Trang tool bị tải lại")
        self.assertTrue(all(job.status == JOB_ERROR and job.error == LOST_JOB_MESSAGE for job in self.jobs[:2]))
        self.assertFalse(self.runner.running)
        reloaded = load_veo3_jobs(self.csv_path)
        self.assertEqual(mark_lost_jobs(reloaded, self.csv_path), 2)
        self.assertEqual(reloaded[0].status, JOB_ERROR)
        self.assertEqual(reloaded[2].status, JOB_PENDING)

    def test_retry_error_job_resubmits_and_finishes(self) -> None:
        self.runner.enqueue(self.jobs[:1], self.settings, "url")
        self.bridge.fail(self.bridge.started[0][0], "Policy violation")
        self.runner._poll()
        self.runner.enqueue(self.jobs[:1], self.settings, "url")
        self.assertEqual(len(self.bridge.started), 2)
        self.bridge.finish(self.bridge.started[1][0])
        self.runner._poll()
        self.assertEqual(self.jobs[0].status, JOB_DONE)


if __name__ == "__main__":
    unittest.main()
