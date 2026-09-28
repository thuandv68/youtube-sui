from __future__ import annotations

import csv
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from features.footage.domain.models import CANDIDATE_DOWNLOADED, SearchInputRow, StockCandidate
from features.footage.project.recovery_service import load_recovery, recovery_path_for_csv, save_recovery


HEADER = ["beat_id", "asset_id", "itemType", "visual_query", "min_media_length", "max_media_length", "avoid", "script", "provider", "path"]


def write_csv(path: Path, rows: list[list[str]]) -> None:
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(HEADER)
        writer.writerows(rows)


def make_row(row_number: int, beat_id: str, path: str = "") -> SearchInputRow:
    return SearchInputRow(
        row_id=f"row-{row_number}",
        row_number=row_number,
        beat_id=beat_id,
        asset_id=beat_id,
        item_type="stock-video",
        main_idea="",
        visual_query=f"query {beat_id}",
        avoid="",
        path=path,
    )


def make_candidate(row: SearchInputRow, suffix: str) -> StockCandidate:
    return StockCandidate(
        candidate_id=f"cand-{suffix}",
        source_row_id=row.row_id,
        source_row_number=row.row_number,
        beat_id=row.beat_id,
        asset_id=row.asset_id,
        main_idea=row.main_idea,
        visual_query=row.visual_query,
        avoid=row.avoid,
        search_query=row.visual_query,
        title=f"Candidate {suffix}",
        item_url=f"https://example.test/{suffix}",
        provider="pexels",
        path=f"D:\\assets\\{suffix}.mp4",
        download_status=CANDIDATE_DOWNLOADED,
    )


class RecoveryServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.csv_path = self.root / "beat.csv"
        self.recovery_root = self.root / "recovery"
        self.patcher = patch("features.footage.project.recovery_service.recovery_dir", return_value=self.recovery_root)
        self.patcher.start()

    def tearDown(self) -> None:
        self.patcher.stop()
        self.tmp.cleanup()

    def test_recovery_path_stays_stable_when_csv_content_changes(self) -> None:
        write_csv(self.csv_path, [["B001", "B001", "stock-video", "query B001", "", "", "", "", "", ""]])
        first = recovery_path_for_csv(self.csv_path)
        write_csv(self.csv_path, [["B001", "B001", "stock-video", "query B001", "", "", "", "pexels", r"D:\assets\one.mp4"]])
        second = recovery_path_for_csv(self.csv_path)

        self.assertEqual(first, second)

    def test_save_recovery_merges_previous_selected_candidates(self) -> None:
        write_csv(self.csv_path, [["B001", "B001", "stock-video", "query B001", "", "", "", "", "", ""]])
        row1 = make_row(1, "B001")
        cand1 = make_candidate(row1, "one")
        save_recovery(self.csv_path, [row1], [cand1])

        write_csv(
            self.csv_path,
            [
                ["B001", "B001", "stock-video", "query B001", "", "", "", "pexels", cand1.path],
                ["B002", "B002", "stock-video", "query B002", "", "", "", "", "", ""],
            ],
        )
        row1_after = make_row(1, "B001", cand1.path)
        row2 = make_row(2, "B002")
        cand2 = make_candidate(row2, "two")
        save_recovery(self.csv_path, [row1_after, row2], [cand2])

        loaded_rows = [make_row(1, "B001", cand1.path), make_row(2, "B002", cand2.path)]
        result = load_recovery(self.csv_path, loaded_rows)

        self.assertIsNotNone(result)
        self.assertEqual([candidate.candidate_id for candidate in result.candidates], [cand1.candidate_id, cand2.candidate_id])


if __name__ == "__main__":
    unittest.main()