"""Backtest cho việc loại trừ candidate đã chọn ở row trước (chống chọn trùng).

Chạy: python -m unittest tests.test_job_runner_dedup -v
"""

from __future__ import annotations

import unittest
from unittest.mock import Mock, patch

from features.footage.domain.models import SelectionResult
from features.footage.application.search_runner import JobRunner
from features.footage.domain.models import ROW_NO_RESULT, StockCandidate, SearchInputRow


class FakeSignal:
    """Signal giả, không cần QCoreApplication để test logic thuần Python."""

    def connect(self, slot) -> None:
        return None


class FakeBrowser:
    """BrowserController giả, ghi lại lệnh thay vì điều khiển browser thật."""

    def __init__(self) -> None:
        self.load_finished = FakeSignal()
        self.loaded_urls: list[str] = []
        self.js_calls: list[str] = []

    def load_url(self, url: str) -> None:
        self.loaded_urls.append(url)

    def run_javascript(self, script: str, callback) -> None:
        self.js_calls.append(script)


def make_row(row_id: str = "row-1") -> SearchInputRow:
    return SearchInputRow(
        row_id=row_id,
        row_number=1,
        beat_id="B01",
        main_idea="idea chinh",
        visual_query="drone city aerial",
        avoid="text",
    )


def make_candidate(item_id: str, row: SearchInputRow, title: str = "Sample video") -> StockCandidate:
    return StockCandidate(
        candidate_id=f"cand_{item_id}",
        source_row_id=row.row_id,
        source_row_number=row.row_number,
        beat_id=row.beat_id,
        main_idea=row.main_idea,
        visual_query=row.visual_query,
        avoid=row.avoid,
        search_query=row.visual_query,
        title=title,
        item_url=f"https://elements.envato.com/item-{item_id}",
        raw_metadata={"debug": {"item_id": item_id}},
    )


def make_runner() -> JobRunner:
    runner = JobRunner(browser=FakeBrowser())
    runner.ai_scoring_enabled = False
    runner.running = True
    runner.rows = [make_row()]
    runner.current_index = 0
    return runner


class CandidateKeyTests(unittest.TestCase):
    def test_prefers_debug_item_id_over_item_url(self) -> None:
        runner = make_runner()
        candidate = make_candidate("abc123", runner.rows[0])
        self.assertEqual(runner._candidate_key(candidate), "abc123")

    def test_falls_back_to_item_url_when_no_debug_item_id(self) -> None:
        runner = make_runner()
        candidate = make_candidate("abc123", runner.rows[0])
        candidate.raw_metadata = {}
        self.assertEqual(runner._candidate_key(candidate), candidate.item_url)


class FinishCurrentRowDedupTests(unittest.TestCase):
    """_finish_current_row phải loại các candidate đã được chọn ở row trước."""

    def test_filters_out_already_used_candidate_before_selection(self) -> None:
        runner = make_runner()
        row = runner.rows[0]
        used_candidate = make_candidate("used-1", row)
        fresh_candidate = make_candidate("fresh-1", row)
        runner._current_row_candidates = [used_candidate, fresh_candidate]
        runner._used_item_keys = {"used-1"}

        with patch("features.footage.application.search_runner.select_candidate_with_rules") as fake_select:
            fake_select.return_value = SelectionResult(candidate=fresh_candidate, method="Rule", message="ok")
            runner._finalize_current_row = Mock()
            runner._finish_current_row(row)

        called_row, called_candidates = fake_select.call_args[0]
        self.assertEqual(called_row, row)
        self.assertEqual(called_candidates, [fresh_candidate])
        self.assertEqual(row.status, "found")
        self.assertIn("fresh-1", runner._used_item_keys)

    def test_ai_scoring_also_receives_only_unused_candidates(self) -> None:
        runner = make_runner()
        runner.ai_scoring_enabled = True
        row = runner.rows[0]
        used_candidate = make_candidate("used-1", row)
        fresh_candidate = make_candidate("fresh-1", row)
        runner._current_row_candidates = [used_candidate, fresh_candidate]
        runner._used_item_keys = {"used-1"}

        with patch.object(runner, "_start_ai_scoring") as fake_start_ai, patch.object(
            runner, "_candidate_asset_path_key", return_value=""
        ):
            runner._finish_current_row(row)

        fake_start_ai.assert_called_once_with(row, [fresh_candidate])

    def test_selected_candidate_key_is_recorded_for_future_rows(self) -> None:
        runner = make_runner()
        row = runner.rows[0]
        candidate = make_candidate("new-1", row)
        selection = SelectionResult(candidate=candidate, method="Rule", message="ok")

        runner._complete_current_row_with_selection(row, selection)

        self.assertIn("new-1", runner._used_item_keys)
        self.assertIn(candidate, runner.selected_candidates)


class CandidatePathDedupTests(unittest.TestCase):
    def test_filters_candidate_when_db_path_matches_prefilled_row_path(self) -> None:
        runner = make_runner()
        current_row = runner.rows[0]
        used_row = make_row("row-used")
        used_row.beat_id = "B00"
        used_row.path = r"D:\library\same.mp4"
        runner.rows = [used_row, current_row]
        duplicate = make_candidate("dup-path", current_row)
        fresh = make_candidate("fresh-path", current_row)
        duplicate_path_key = runner._asset_path_key(used_row.path)

        with patch.object(
            runner,
            "_candidate_asset_path_key",
            side_effect=lambda candidate: duplicate_path_key if candidate is duplicate else "",
        ):
            available = runner._available_candidates_for_row(current_row, [duplicate, fresh])

        self.assertEqual(available, [fresh])

    def test_filters_candidate_when_db_path_matches_previous_selected_candidate(self) -> None:
        runner = make_runner()
        current_row = runner.rows[0]
        used_row = make_row("row-used")
        used_row.beat_id = "B00"
        previous = make_candidate("previous-item", used_row)
        duplicate = make_candidate("dup-path", current_row)
        fresh = make_candidate("fresh-path", current_row)
        duplicate_path_key = runner._asset_path_key(r"D:\library\same.mp4")
        runner.rows = [used_row, current_row]
        runner.selected_candidates = [previous]
        runner._refresh_used_item_keys()

        def fake_path_key(candidate: StockCandidate) -> str:
            if candidate is previous or candidate is duplicate:
                return duplicate_path_key
            return ""

        with patch.object(runner, "_candidate_asset_path_key", side_effect=fake_path_key):
            available = runner._available_candidates_for_row(current_row, [duplicate, fresh])

        self.assertEqual(available, [fresh])

class TopUpRoundTests(unittest.TestCase):
    """Khi toàn bộ candidate gom được đều đã bị dùng, phải search lại 1 vòng lấy thêm top."""

    def test_triggers_single_topup_round_when_pool_fully_used(self) -> None:
        runner = make_runner()
        row = runner.rows[0]
        used_candidate = make_candidate("used-1", row)
        runner._current_row_candidates = [used_candidate]
        runner._used_item_keys = {"used-1"}
        base_target = runner.target_candidates_per_query

        with patch.object(runner, "_process_next_query") as fake_next_query:
            runner._finish_current_row(row)

        fake_next_query.assert_called_once()
        self.assertTrue(runner._row_topup_used)
        self.assertEqual(runner._current_target_per_query, base_target * 2)
        self.assertEqual(runner._current_query_index, -1)
        # Chưa finalize row vội, phải đợi vòng top-up chạy xong.
        self.assertNotEqual(row.status, ROW_NO_RESULT)

    def test_does_not_topup_twice_marks_no_result_after_one_round(self) -> None:
        runner = make_runner()
        row = runner.rows[0]
        used_candidate = make_candidate("used-1", row)
        runner._current_row_candidates = [used_candidate]
        runner._used_item_keys = {"used-1"}
        runner._row_topup_used = True  # đã top-up 1 vòng rồi, vòng này vẫn full trùng

        with patch.object(runner, "_process_next_query") as fake_next_query, patch.object(
            runner, "_finalize_current_row"
        ) as fake_finalize:
            runner._finish_current_row(row)

        fake_next_query.assert_not_called()
        fake_finalize.assert_called_once_with(row)
        self.assertEqual(row.status, ROW_NO_RESULT)
        self.assertIn("request khác trước đó", row.error)

    def test_row_with_zero_candidates_never_triggers_topup(self) -> None:
        """Trường hợp không tìm được candidate nào thì không cần chạy top-up."""
        runner = make_runner()
        row = runner.rows[0]
        runner._current_row_candidates = []

        with patch.object(runner, "_process_next_query") as fake_next_query, patch.object(
            runner, "_finalize_current_row"
        ) as fake_finalize:
            runner._finish_current_row(row)

        fake_next_query.assert_not_called()
        fake_finalize.assert_called_once_with(row)
        self.assertEqual(row.status, ROW_NO_RESULT)
        self.assertEqual(row.error, "Không tìm thấy candidate phù hợp để chọn.")


class ExtractResultRowLevelDedupTests(unittest.TestCase):
    """_handle_extract_result không được gom trùng 1 candidate 2 lần trong cùng row."""

    def test_same_item_from_repeated_extract_only_counted_once(self) -> None:
        runner = make_runner()
        row = runner.rows[0]
        runner._current_queries = [row.visual_query]
        runner._current_query_index = 0
        runner._current_query = row.visual_query
        runner._extract_attempt = 1
        runner._current_row_candidates = []
        runner._current_row_seen_keys = set()
        runner._current_query_candidates = {}

        raw_item = {
            "item_url": "https://elements.envato.com/item-dup",
            "title": "Same stock video",
            "debug": {"item_id": "dup-1"},
        }

        with patch.object(runner, "_process_next_query"):
            runner._handle_extract_result({"results": [raw_item]})

        # Extractor chạy lại cùng query và thấy đúng item đó.
        runner._current_query_candidates = {}
        with patch.object(runner, "_process_next_query"):
            runner._handle_extract_result({"results": [raw_item]})

        self.assertEqual(len(runner._current_row_candidates), 1)


class ProviderRoutingTests(unittest.TestCase):
    def test_pexels_row_uses_provider_search_without_loading_envato(self) -> None:
        runner = make_runner()
        row = runner.rows[0]
        row.provider = "pexels"
        runner._current_queries = [row.visual_query]
        runner._current_query_index = -1
        runner._current_target_per_query = 5

        with patch.object(runner, "_start_provider_search") as fake_provider_search:
            runner._process_next_query()

        fake_provider_search.assert_called_once_with(row, "pexels")
        self.assertEqual(runner.browser.loaded_urls, [])

    def test_pixabay_row_uses_provider_search_without_loading_envato(self) -> None:
        runner = make_runner()
        row = runner.rows[0]
        row.provider = "pixabay"
        runner._current_queries = [row.visual_query]
        runner._current_query_index = -1
        runner._current_target_per_query = 5

        with patch.object(runner, "_start_provider_search") as fake_provider_search:
            runner._process_next_query()

        fake_provider_search.assert_called_once_with(row, "pixabay")
        self.assertEqual(runner.browser.loaded_urls, [])

    def test_unsupported_provider_marks_row_error(self) -> None:
        runner = make_runner()
        row = runner.rows[0]
        runner._current_queries = [row.visual_query]
        runner._current_query_index = -1

        # Mọi alias hiện tại (envato/pexels/pixabay) đều đã có route xử lý; giả lập
        # 1 provider được alias nhận diện nhưng workflow chưa hỗ trợ để test nhánh lỗi.
        with (
            patch.object(runner, "_row_provider", return_value="shutterstock"),
            patch.object(runner, "_finalize_current_row") as fake_finalize,
        ):
            runner._process_next_query()

        fake_finalize.assert_called_once_with(row)
        self.assertEqual(row.status, "error")
        self.assertIn("Provider", row.error)


if __name__ == "__main__":
    unittest.main()
