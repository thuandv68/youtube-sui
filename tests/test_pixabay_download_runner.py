from __future__ import annotations

import unittest
from unittest.mock import patch

from features.footage.domain.models import StockCandidate
from features.footage.application.download_runner import DownloadRunner


class FakeSignal:
    def connect(self, slot) -> None:
        return None


class FakeProfile:
    def __init__(self) -> None:
        self.downloadRequested = FakeSignal()

    def httpUserAgent(self) -> str:
        return "TestAgent/1.0"


class FakeBrowser:
    def __init__(self) -> None:
        self.load_finished = FakeSignal()
        self.profile = FakeProfile()
        self.loaded_urls: list[str] = []

    def load_url(self, url: str) -> None:
        self.loaded_urls.append(url)


def make_pixabay_candidate() -> StockCandidate:
    return StockCandidate(
        candidate_id="pixabay_1",
        source_row_id="row_1",
        source_row_number=2,
        beat_id="B001",
        main_idea="",
        visual_query="ranch gate",
        avoid="",
        search_query="ranch gate",
        title="Ranch Gate",
        item_url="https://pixabay.com/videos/ranch-gate-123/",
        provider="pixabay",
        raw_metadata={
            "provider": "pixabay",
            "pixabay_asset": {
                "videos": {
                    "medium": {"url": "https://cdn.pixabay.com/video/ranch_medium.mp4", "width": 1920, "height": 1080},
                }
            },
        },
    )


class PixabayDownloadRunnerTests(unittest.TestCase):
    def test_pixabay_candidate_uses_direct_download_branch(self) -> None:
        runner = DownloadRunner(FakeBrowser())
        runner.running = True
        runner.output_dir = None
        runner._active_candidate = make_pixabay_candidate()

        with patch.object(runner, "_start_direct_provider_download_attempt") as fake_start:
            runner._start_active_download_attempt()

        fake_start.assert_called_once_with("pixabay")
        self.assertEqual(runner.browser.loaded_urls, [])


if __name__ == "__main__":
    unittest.main()
