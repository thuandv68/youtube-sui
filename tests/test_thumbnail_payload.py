from __future__ import annotations

import json
import unittest

from features.footage.ai.prompts import build_ai_scoring_input, build_ai_scoring_multimodal_content
from features.footage.ai.thumbnail_payload import prepare_candidate_thumbnail_inputs
from features.footage.domain.models import SearchInputRow, StockCandidate


def make_candidate(index: int, thumbnail_url: str | None = None) -> StockCandidate:
    return StockCandidate(
        candidate_id=f"cand-{index}",
        source_row_id="row-1",
        source_row_number=1,
        beat_id="B01",
        main_idea="idea",
        visual_query="city aerial",
        avoid="",
        search_query="city aerial",
        title=f"Candidate {index}",
        item_url=f"https://example.test/item-{index}",
        thumbnail_url=thumbnail_url if thumbnail_url is not None else f"https://example.test/thumb-{index}.jpg?auto=compress",
    )


class ThumbnailPayloadTests(unittest.TestCase):
    def test_default_prepare_uses_every_candidate_thumbnail_url_without_fetching(self) -> None:
        candidates = [make_candidate(index) for index in range(30)]

        results = prepare_candidate_thumbnail_inputs(candidates)

        self.assertEqual(len(results), len(candidates))
        self.assertEqual(results[0].source_url, candidates[0].thumbnail_url)

    def test_keeps_duplicate_urls_as_separate_candidate_attachments(self) -> None:
        candidates = [
            make_candidate(1, "https://example.test/a.jpg"),
            make_candidate(2, "https://example.test/a.jpg"),
            make_candidate(3, ""),
            make_candidate(4, "file:///tmp/a.jpg"),
            make_candidate(5, "https://example.test/b.jpg"),
        ]

        results = prepare_candidate_thumbnail_inputs(candidates)

        self.assertEqual([result.candidate_id for result in results], ["cand-1", "cand-2", "cand-5"])
        self.assertEqual(
            [result.source_url for result in results],
            ["https://example.test/a.jpg", "https://example.test/a.jpg", "https://example.test/b.jpg"],
        )

    def test_ai_prompt_omits_thumbnail_url_but_sends_low_detail_images(self) -> None:
        row = SearchInputRow(
            row_id="row-1",
            row_number=1,
            beat_id="B01",
            main_idea="idea",
            visual_query="city aerial",
            avoid="rain",
        )
        candidates = [make_candidate(1)]
        thumbnails = prepare_candidate_thumbnail_inputs(candidates)

        text_payload = build_ai_scoring_input(row, candidates)
        content = build_ai_scoring_multimodal_content(row, candidates, thumbnails)
        image_parts = [part for part in content if part.get("type") == "input_image"]

        self.assertNotIn("thumbnail_url", json.dumps(text_payload))
        self.assertEqual(image_parts, [{"type": "input_image", "image_url": candidates[0].thumbnail_url, "detail": "low"}])
    def test_respects_max_images_without_generating_alternate_urls(self) -> None:
        candidates = [make_candidate(index) for index in range(5)]

        results = prepare_candidate_thumbnail_inputs(candidates, max_images=2)

        self.assertEqual(len(results), 2)
        self.assertEqual(results[1].source_url, candidates[1].thumbnail_url)


if __name__ == "__main__":
    unittest.main()
