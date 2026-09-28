"""Chan hoi quy: JobRunner.start() khong duoc xoa trang thai row da co asset.

Loi that: start() reset moi row ve ROW_FOUND (neu co recovery) hoac ROW_PENDING,
lam mat trang thai Ready cua row da co `path` trong CSV -> tool di tim footage lai.

Luu y ve chat luong test: ban kiem chung truoc do mock `runner.start` nen vong lap
reset nay khong bao gio chay, che mat dung loi can tim. Test o day goi start() THAT,
chi mock `_process_next_row` (chay SAU vong lap) de khong keo theo ca workflow.
"""

from __future__ import annotations

import unittest
from unittest.mock import patch

from features.footage.domain.models import (
    CANDIDATE_DOWNLOADED,
    CANDIDATE_DOWNLOAD_PENDING,
    CANDIDATE_REUSED,
    ROW_ASSET_DOWNLOADED,
    ROW_ASSET_PREFILLED,
    ROW_ASSET_REUSED,
    ROW_FOUND,
    ROW_PENDING,
)


def build_rows():
    from tests.test_job_runner_dedup import make_row

    ready = make_row("row-ready")
    ready.row_number = 2
    ready.beat_id = "B012"
    ready.path = r"D:\kho\cu\a.mp4"
    ready.status = ROW_ASSET_PREFILLED

    recovered = make_row("row-recovered")
    recovered.row_number = 3
    recovered.beat_id = "B001"

    plain = make_row("row-plain")
    plain.row_number = 4
    plain.beat_id = "B007"

    return ready, recovered, plain


class StartKeepsAssetStatusTests(unittest.TestCase):
    def _start(self, rows, recovered_candidates=None):
        from tests.test_job_runner_dedup import FakeBrowser
        from features.footage.application.search_runner import JobRunner

        runner = JobRunner(browser=FakeBrowser())
        with patch.object(runner, "_process_next_row"):
            runner.start(rows, recovered_candidates=recovered_candidates or [])
        return runner

    def test_ready_row_survives_start_without_recovery(self) -> None:
        ready, recovered, plain = build_rows()
        self._start([ready, recovered, plain])

        self.assertEqual(ready.status, ROW_ASSET_PREFILLED, "row co asset phai giu Ready")
        self.assertEqual(recovered.status, ROW_PENDING)
        self.assertEqual(plain.status, ROW_PENDING)

    def test_ready_row_survives_start_with_recovery(self) -> None:
        """Bam "tiep tuc tu card da luu" cung khong duoc lam mat Ready."""
        from tests.test_job_runner_dedup import make_candidate

        ready, recovered, plain = build_rows()
        candidate = make_candidate("abc123", recovered)
        candidate.download_status = CANDIDATE_DOWNLOAD_PENDING

        self._start([ready, recovered, plain], recovered_candidates=[candidate])

        self.assertEqual(ready.status, ROW_ASSET_PREFILLED, "row co asset phai giu Ready")
        self.assertEqual(recovered.status, ROW_FOUND, "card da chon nhung chua tai -> Selected")
        self.assertEqual(plain.status, ROW_PENDING)

    def test_recovered_downloaded_candidate_shows_downloaded_right_away(self) -> None:
        from tests.test_job_runner_dedup import make_candidate

        ready, recovered, plain = build_rows()
        candidate = make_candidate("abc123", recovered)
        candidate.download_status = CANDIDATE_DOWNLOADED

        self._start([ready, recovered, plain], recovered_candidates=[candidate])
        self.assertEqual(recovered.status, ROW_ASSET_DOWNLOADED)

    def test_recovered_reused_candidate_shows_reused_right_away(self) -> None:
        from tests.test_job_runner_dedup import make_candidate

        ready, recovered, plain = build_rows()
        candidate = make_candidate("abc123", recovered)
        candidate.download_status = CANDIDATE_REUSED

        self._start([ready, recovered, plain], recovered_candidates=[candidate])
        self.assertEqual(recovered.status, ROW_ASSET_REUSED)

    def test_all_asset_ready_statuses_are_preserved(self) -> None:
        from tests.test_job_runner_dedup import make_row

        rows = []
        for index, status in enumerate(
            (ROW_ASSET_PREFILLED, ROW_ASSET_DOWNLOADED, ROW_ASSET_REUSED), start=2
        ):
            row = make_row(f"row-{status}")
            row.row_number = index
            row.path = r"D:\kho\a.mp4"
            row.status = status
            rows.append(row)

        self._start(rows)
        self.assertEqual([row.status for row in rows], [ROW_ASSET_PREFILLED, ROW_ASSET_DOWNLOADED, ROW_ASSET_REUSED])

    def test_error_is_cleared_but_status_kept(self) -> None:
        ready, _, _ = build_rows()
        ready.error = "loi cu tu lan chay truoc"
        self._start([ready])
        self.assertEqual(ready.error, "")
        self.assertEqual(ready.status, ROW_ASSET_PREFILLED)


if __name__ == "__main__":
    unittest.main()
