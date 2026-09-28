from __future__ import annotations

import csv
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from features.footage.project.csv_loader import load_search_input_csv
from features.footage.project.csv_progress import (
    CsvProgress,
    apply_existing_asset_status,
    candidate_progress_key,
    row_progress_key,
)
from features.footage.domain.models import (
    CANDIDATE_REUSED,
    ROW_ASSET_DOWNLOADED,
    ROW_ASSET_PREFILLED,
    ROW_ASSET_REUSED,
    ROW_PENDING,
    SearchInputRow,
    StockCandidate,
)


HEADER_WITHOUT_MAIN_IDEA = [
    "beat_id",
    "asset_id",
    "itemType",
    "visual_query",
    "min_media_length",
    "max_media_length",
    "avoid",
    "script",
    "provider",
    "path",
]


def write_csv(path: Path, rows: list[list[str]]) -> None:
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(HEADER_WITHOUT_MAIN_IDEA)
        normalized_rows = []
        for row in rows:
            normalized_rows.append([row[0], row[0], *row[1:]])
        writer.writerows(normalized_rows)


class IsolatedProgressDirMixin:
    """Moi test dung thu muc state rieng, tuyet doi khong ghi vao data/ that."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.csv_path = Path(self.tmp.name) / "beat.csv"
        self._patcher = patch(
            "features.footage.project.csv_progress.progress_dir",
            return_value=Path(self.tmp.name) / "progress",
        )
        self._patcher.start()

    def tearDown(self) -> None:
        self._patcher.stop()
        self.tmp.cleanup()




class CsvWithoutMainIdeaTests(IsolatedProgressDirMixin, unittest.TestCase):
    """CSV cau truc moi khong con cot main_idea van phai load duoc."""

    def test_loads_csv_without_main_idea_column(self) -> None:
        write_csv(
            self.csv_path,
            [
                ["B021", "photos", "cropland aerial", "", "", "no text", "", "", ""],
                ["B024", "photos", "ranch listing", "", "", "", "", "", ""],
            ],
        )
        rows = load_search_input_csv(self.csv_path)
        self.assertEqual([row.beat_id for row in rows], ["B021", "B024"])
        self.assertEqual(rows[0].main_idea, "", "khong co cot main_idea thi de rong")


class MarkExistingAssetTests(IsolatedProgressDirMixin, unittest.TestCase):
    def _load(self) -> list[SearchInputRow]:
        return load_search_input_csv(self.csv_path)

    def test_row_with_path_is_marked_prefilled(self) -> None:
        write_csv(
            self.csv_path,
            [
                ["B021", "photos", "cropland", "", "", "", "", "pexels", r"D:\kho\anh.jpg"],
                ["B024", "photos", "ranch", "", "", "", "", "", ""],
            ],
        )
        rows = self._load()
        prefilled, downloaded = apply_existing_asset_status(rows, self.csv_path)

        self.assertEqual((prefilled, downloaded), (1, 0))
        self.assertEqual(rows[0].status, ROW_ASSET_PREFILLED)
        self.assertEqual(rows[1].status, ROW_PENDING, "row chua co path van chay binh thuong")

    def test_row_filled_by_tool_is_marked_downloaded_after_reload(self) -> None:
        """Kich ban: tool chay, dien path roi dung giua chung, sau do chon lai CSV."""
        write_csv(
            self.csv_path,
            [
                ["B021", "photos", "cropland", "", "", "", "", "pexels", r"D:\kho\co_san.jpg"],
                ["B024", "photos", "ranch", "", "", "", "", "", ""],
            ],
        )
        rows = self._load()

        # Tool chay va dien path cho row 2.
        tool_row = rows[1]
        CsvProgress.load(self.csv_path).mark_filled(
            row_progress_key(tool_row), "pexels", r"D:\kho\tool_tai.jpg"
        )
        write_csv(
            self.csv_path,
            [
                ["B021", "photos", "cropland", "", "", "", "", "pexels", r"D:\kho\co_san.jpg"],
                ["B024", "photos", "ranch", "", "", "", "", "pexels", r"D:\kho\tool_tai.jpg"],
            ],
        )

        # Chon lai CSV: ca 2 row deu co path nhung nguon goc khac nhau.
        reloaded = self._load()
        prefilled, downloaded = apply_existing_asset_status(reloaded, self.csv_path)

        self.assertEqual((prefilled, downloaded), (1, 1))
        self.assertEqual(reloaded[0].status, ROW_ASSET_PREFILLED, "row co san tu truoc")
        self.assertEqual(reloaded[1].status, ROW_ASSET_DOWNLOADED, "row do tool tai")

    def test_progress_survives_csv_content_change(self) -> None:
        """State khoa theo duong dan CSV, khong theo noi dung - vi tool tu ghi vao CSV."""
        write_csv(self.csv_path, [["B021", "photos", "cropland", "", "", "", "", "", ""]])
        row = self._load()[0]
        CsvProgress.load(self.csv_path).mark_filled(row_progress_key(row), "pexels", "x.jpg")

        # Ghi lai CSV voi noi dung khac (them provider/path) -> van phai nho.
        write_csv(self.csv_path, [["B021", "photos", "cropland", "", "", "", "", "pexels", "x.jpg"]])
        reloaded = self._load()[0]
        self.assertTrue(CsvProgress.load(self.csv_path).was_filled_by_tool(reloaded))

    def test_candidate_key_matches_row_key(self) -> None:
        write_csv(self.csv_path, [["B021", "photos", "cropland", "", "", "", "", "", ""]])
        row = self._load()[0]
        candidate = StockCandidate(
            candidate_id="c1",
            source_row_id=row.row_id,
            source_row_number=row.row_number,
            beat_id=row.beat_id,
            main_idea="",
            visual_query=row.visual_query,
            avoid="",
            search_query=row.visual_query,
            title="t",
            item_url="https://x/y",
        )
        self.assertEqual(candidate_progress_key(candidate), row_progress_key(row))

    def test_clear_forgets_everything(self) -> None:
        write_csv(self.csv_path, [["B021", "photos", "cropland", "", "", "", "", "", ""]])
        row = self._load()[0]
        progress = CsvProgress.load(self.csv_path)
        progress.mark_filled(row_progress_key(row), "pexels", "x.jpg")
        progress.clear()
        self.assertFalse(CsvProgress.load(self.csv_path).was_filled_by_tool(row))


class ReapplyAfterResetTests(IsolatedProgressDirMixin, unittest.TestCase):
    """Bam Start se reset row ve pending -> phai danh dau lai, khong duoc mat Ready."""

    def test_status_survives_a_status_reset(self) -> None:
        write_csv(
            self.csv_path,
            [
                ["B012", "photos", "mechanic hand", "", "", "", "", "envato", r"D:\kho\cu.mp4"],
                ["B013", "photos", "suit jacket", "", "", "", "", "", ""],
            ],
        )
        rows = load_search_input_csv(self.csv_path)
        self.assertEqual(apply_existing_asset_status(rows, self.csv_path), (1, 0))
        self.assertEqual(rows[0].status, ROW_ASSET_PREFILLED)

        # Mo phong doan reset trong _start_search
        for row in rows:
            row.status = ROW_PENDING
            row.error = ""
        self.assertEqual(rows[0].status, ROW_PENDING, "reset xong thi mat dau")

        # Danh dau lai -> phai tro ve Ready
        apply_existing_asset_status(rows, self.csv_path)
        self.assertEqual(rows[0].status, ROW_ASSET_PREFILLED, "phai lay lai duoc trang thai")
        self.assertEqual(rows[1].status, ROW_PENDING, "row khong co asset van pending")

    def test_reused_row_keeps_reused_after_reset(self) -> None:
        write_csv(
            self.csv_path,
            [["B012", "photos", "mechanic hand", "", "", "", "", "envato", r"D:\kho.mp4"]],
        )
        rows = load_search_input_csv(self.csv_path)
        CsvProgress.load(self.csv_path).mark_filled(
            row_progress_key(rows[0]), "envato", r"D:\kho.mp4", CANDIDATE_REUSED
        )
        for row in rows:
            row.status = ROW_PENDING
        apply_existing_asset_status(rows, self.csv_path)
        self.assertEqual(rows[0].status, ROW_ASSET_REUSED)


class StartSearchResetTests(IsolatedProgressDirMixin, unittest.TestCase):
    """Bam Start (chay lai tu dau) khong duoc lam mat trang thai row da co asset.

    Test goi thang `MainWindow._reset_rows_for_new_run` tren instance rong -
    method nay chi doc self.rows/self.csv_path nen khong can dung QApplication.
    """

    def test_reset_for_new_run_keeps_asset_rows(self) -> None:
        from ui.main_window import MainWindow

        write_csv(
            self.csv_path,
            [
                ["B012", "photos", "mechanic hand", "", "", "", "", "envato", r"D:\kho.mp4"],
                ["B013", "photos", "suit jacket", "", "", "", "", "", ""],
            ],
        )
        rows = load_search_input_csv(self.csv_path)
        apply_existing_asset_status(rows, self.csv_path)
        rows[0].status = ROW_ASSET_PREFILLED  # trang thai truoc khi bam Start

        window = MainWindow.__new__(MainWindow)
        window.rows = rows
        window.csv_path = self.csv_path
        window._reset_rows_for_new_run()

        self.assertEqual(rows[0].status, ROW_ASSET_PREFILLED, "row co asset phai giu Ready sau khi bam Start")
        self.assertEqual(rows[1].status, ROW_PENDING, "row khong co asset phai ve pending de search")


class JobRunnerSkipTests(unittest.TestCase):
    """Row da co asset thi khong duoc search (khong ton quota provider)."""

    def test_asset_ready_row_is_skipped_without_search(self) -> None:
        from tests.test_job_runner_dedup import make_runner

        runner = make_runner()
        row = runner.rows[0]
        row.status = ROW_ASSET_PREFILLED
        runner.current_index = -1

        with patch.object(runner, "_process_next_query") as fake_query, patch.object(
            runner, "_start_provider_search"
        ) as fake_provider:
            runner._process_next_row()

        fake_query.assert_not_called()
        fake_provider.assert_not_called()
        self.assertEqual(runner.browser.loaded_urls, [], "khong duoc mo browser cho row nay")


if __name__ == "__main__":
    unittest.main()
