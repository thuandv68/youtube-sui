"""Chan hoi quy: trang thai row lay tu recovery phai giu dung "Downloaded"/"Reused".

Loi that: `_process_next_row` gan `row.status = ROW_FOUND` cho MOI row lay tu recovery,
khong xet candidate da tai xong chua -> nhan trong queue bi ha tu "Downloaded" ve
"Selected" ngay khi chay lai, lech voi trang thai truoc luc tat tool.
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from features.footage.project.csv_progress import CsvProgress, row_progress_key
from features.footage.domain.models import (
    CANDIDATE_DOWNLOADED,
    CANDIDATE_DOWNLOAD_ERROR,
    CANDIDATE_DOWNLOAD_PENDING,
    CANDIDATE_REUSED,
    ROW_ASSET_DOWNLOADED,
    ROW_ASSET_REUSED,
    ROW_FOUND,
)
from features.footage.ui.queue_table import QueueTableController
from features.footage.application.search_runner import DOWNLOADED_TO_ROW_STATUS


class RecoveredRowStatusTests(unittest.TestCase):
    def _run_recovered_row(self, download_status: str) -> str:
        from tests.test_job_runner_dedup import make_candidate, make_runner

        runner = make_runner()
        row = runner.rows[0]
        candidate = make_candidate("abc123", row)
        candidate.download_status = download_status
        runner._recovered_candidates_by_row_id = {row.row_id: candidate}
        runner.current_index = -1

        with patch.object(runner, "_process_next_query"):
            runner._process_next_row()
        return row.status

    def test_downloaded_candidate_keeps_downloaded_status(self) -> None:
        self.assertEqual(self._run_recovered_row(CANDIDATE_DOWNLOADED), ROW_ASSET_DOWNLOADED)

    def test_reused_candidate_keeps_reused_status(self) -> None:
        self.assertEqual(self._run_recovered_row(CANDIDATE_REUSED), ROW_ASSET_REUSED)

    def test_pending_candidate_is_still_selected(self) -> None:
        """Chua tai thi van la "Selected" de con download tiep."""
        self.assertEqual(self._run_recovered_row(CANDIDATE_DOWNLOAD_PENDING), ROW_FOUND)

    def test_failed_download_is_still_selected_so_user_can_retry(self) -> None:
        self.assertEqual(self._run_recovered_row(CANDIDATE_DOWNLOAD_ERROR), ROW_FOUND)


class QueueLabelTests(unittest.TestCase):
    """Nhan hien thi phai khop trang thai, khong lech giua truoc/sau khi tat tool."""

    def setUp(self) -> None:
        # Khong dung QueueTableController() vi no tao QTableWidget -> can QApplication.
        # `row_status_text` chi doc self.phase nen dung instance rong la du.
        self.queue = QueueTableController.__new__(QueueTableController)
        self.queue.phase = "search"

    def test_downloaded_row_shows_downloaded(self) -> None:
        self.assertEqual(self.queue.row_status_text(ROW_ASSET_DOWNLOADED), "Downloaded")

    def test_reused_row_shows_reused(self) -> None:
        self.assertEqual(self.queue.row_status_text(ROW_ASSET_REUSED), "Reused")

    def test_selected_row_shows_selected(self) -> None:
        self.assertEqual(self.queue.row_status_text(ROW_FOUND), "Selected")

    def test_asset_ready_labels_show_even_before_start(self) -> None:
        self.queue.phase = "idle"
        self.assertEqual(self.queue.row_status_text(ROW_ASSET_DOWNLOADED), "Downloaded")
        self.assertEqual(self.queue.row_status_text(ROW_ASSET_REUSED), "Reused")
        self.assertEqual(self.queue.row_status_text(ROW_FOUND), "", "trang thai chay thi an khi idle")


class MappingTests(unittest.TestCase):
    def test_mapping_covers_both_finished_states(self) -> None:
        self.assertEqual(DOWNLOADED_TO_ROW_STATUS[CANDIDATE_DOWNLOADED], ROW_ASSET_DOWNLOADED)
        self.assertEqual(DOWNLOADED_TO_ROW_STATUS[CANDIDATE_REUSED], ROW_ASSET_REUSED)
        self.assertNotIn(CANDIDATE_DOWNLOAD_PENDING, DOWNLOADED_TO_ROW_STATUS)


class ProgressRemembersReuseTests(unittest.TestCase):
    """Mo lai CSV: row tool "reuse" phai hien Reused, row tool tai ve hien Downloaded."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self._patcher = patch(
            "features.footage.project.csv_progress.progress_dir",
            return_value=Path(self.tmp.name) / "progress",
        )
        self._patcher.start()
        self.csv_path = Path(self.tmp.name) / "beat.csv"

    def tearDown(self) -> None:
        self._patcher.stop()
        self.tmp.cleanup()

    def test_reuse_and_download_are_remembered_separately(self) -> None:
        from tests.test_job_runner_dedup import make_row

        downloaded_row = make_row("row-downloaded")
        downloaded_row.row_number = 2
        reused_row = make_row("row-reused")
        reused_row.row_number = 3
        reused_row.beat_id = "B02"

        progress = CsvProgress.load(self.csv_path)
        progress.mark_filled(row_progress_key(downloaded_row), "envato", "a.mp4", CANDIDATE_DOWNLOADED)
        progress.mark_filled(row_progress_key(reused_row), "envato", "b.mp4", CANDIDATE_REUSED)

        reloaded = CsvProgress.load(self.csv_path)
        self.assertEqual(reloaded.download_status_of(downloaded_row), CANDIDATE_DOWNLOADED)
        self.assertEqual(reloaded.download_status_of(reused_row), CANDIDATE_REUSED)

    def test_missing_status_defaults_to_empty(self) -> None:
        from tests.test_job_runner_dedup import make_row

        row = make_row("row-1")
        CsvProgress.load(self.csv_path).mark_filled(row_progress_key(row), "envato", "a.mp4")
        self.assertEqual(CsvProgress.load(self.csv_path).download_status_of(row), "")


if __name__ == "__main__":
    unittest.main()
