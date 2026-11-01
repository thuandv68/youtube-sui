from __future__ import annotations

import unittest

from features.generation.application.muse_runner import (
    _shared_reference_paths,
    _take_muse_batch_jobs,
)
from features.generation.domain.models import VideoJob


def _job(asset_id: str, *refs: str) -> VideoJob:
    return VideoJob(
        index=1,
        row_number=1,
        asset_id=asset_id,
        prompt=f"prompt {asset_id}",
        reference_paths=list(refs),
    )


class MuseReferenceBatchingTests(unittest.TestCase):
    def test_groups_consecutive_jobs_with_same_reference(self) -> None:
        queue = [_job("A1", "/ref/tank.jpg"), _job("A2", "/ref/tank.jpg"), _job("A3", "/ref/tank.jpg")]
        jobs = _take_muse_batch_jobs(queue, 3)
        self.assertEqual([job.asset_id for job in jobs], ["A1", "A2", "A3"])
        self.assertEqual(_shared_reference_paths(jobs), ["/ref/tank.jpg"])

    def test_stops_batch_when_reference_changes(self) -> None:
        queue = [_job("A1", "/ref/front.jpg"), _job("A2", "/ref/front.jpg"), _job("A3", "/ref/side.jpg")]
        jobs = _take_muse_batch_jobs(queue, 3)
        self.assertEqual([job.asset_id for job in jobs], ["A1", "A2"])

    def test_keeps_no_reference_jobs_separate_from_reference_jobs(self) -> None:
        queue = [_job("A1"), _job("A2"), _job("A3", "/ref/tank.jpg")]
        jobs = _take_muse_batch_jobs(queue, 3)
        self.assertEqual([job.asset_id for job in jobs], ["A1", "A2"])
        self.assertEqual(_shared_reference_paths(jobs), [])

    def test_same_reference_set_can_have_different_order(self) -> None:
        jobs = [_job("A1", "/ref/front.jpg", "/ref/side.jpg"), _job("A2", "/ref/side.jpg", "/ref/front.jpg")]
        selected = _take_muse_batch_jobs(jobs, 2)
        self.assertEqual(len(selected), 2)
        self.assertEqual(_shared_reference_paths(selected), ["/ref/front.jpg", "/ref/side.jpg"])


if __name__ == "__main__":
    unittest.main()
