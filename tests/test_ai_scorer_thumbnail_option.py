from __future__ import annotations

import unittest
from unittest.mock import patch

from features.footage.ai.scorer import select_candidate_with_openai
from features.footage.ai.types import AIEngineResult
from features.footage.domain.models import SearchInputRow, StockCandidate


class FakeOpenAIClient:
    instances: list["FakeOpenAIClient"] = []

    def __init__(self, api_key: str = "") -> None:
        self.api_key = api_key
        self.text_calls = 0
        self.content_calls = 0
        self.last_content = None
        FakeOpenAIClient.instances.append(self)

    def create_text_response(self, **_kwargs) -> AIEngineResult:
        self.text_calls += 1
        return AIEngineResult(text="cand-1", usage={"input_tokens": 10, "output_tokens": 1})

    def create_content_response(self, **kwargs) -> AIEngineResult:
        self.content_calls += 1
        self.last_content = kwargs.get("content")
        return AIEngineResult(text="cand-1", usage={"input_tokens": 50, "output_tokens": 1})


def make_row() -> SearchInputRow:
    return SearchInputRow(
        row_id="row-1",
        row_number=1,
        beat_id="B01",
        main_idea="",
        visual_query="city aerial",
        avoid="",
    )


def make_candidate() -> StockCandidate:
    return StockCandidate(
        candidate_id="cand-1",
        source_row_id="row-1",
        source_row_number=1,
        beat_id="B01",
        main_idea="",
        visual_query="city aerial",
        avoid="",
        search_query="city aerial",
        title="City aerial",
        item_url="https://example.test/item",
        thumbnail_url="https://example.test/thumb.jpg",
    )


class OpenAIThumbnailScoringOptionTests(unittest.TestCase):
    def setUp(self) -> None:
        FakeOpenAIClient.instances = []

    def test_text_only_when_thumbnail_scoring_disabled(self) -> None:
        with patch("features.footage.ai.scorer.OpenAIClient", FakeOpenAIClient):
            select_candidate_with_openai(make_row(), [make_candidate()], "key", "gpt-5-mini")

        client = FakeOpenAIClient.instances[0]
        self.assertEqual(client.text_calls, 1)
        self.assertEqual(client.content_calls, 0)

    def test_sends_low_detail_image_when_thumbnail_scoring_enabled(self) -> None:
        with patch("features.footage.ai.scorer.OpenAIClient", FakeOpenAIClient):
            select_candidate_with_openai(
                make_row(),
                [make_candidate()],
                "key",
                "gpt-5-mini",
                thumbnail_scoring_enabled=True,
            )

        client = FakeOpenAIClient.instances[0]
        image_parts = [part for part in client.last_content if part.get("type") == "input_image"]
        self.assertEqual(client.text_calls, 0)
        self.assertEqual(client.content_calls, 1)
        self.assertEqual(image_parts, [{"type": "input_image", "image_url": "https://example.test/thumb.jpg", "detail": "low"}])


if __name__ == "__main__":
    unittest.main()
