from __future__ import annotations

import unittest
from unittest.mock import patch

from features.footage.domain.models import StockCandidate
from features.footage.application.download_runner import DownloadRunner
from features.footage.application.download_utils import filename_from_url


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


def make_pexels_candidate() -> StockCandidate:
    return StockCandidate(
        candidate_id="pexels_1",
        source_row_id="row_1",
        source_row_number=2,
        beat_id="B001",
        main_idea="",
        visual_query="ranch gate",
        avoid="",
        search_query="ranch gate",
        title="Ranch Gate",
        item_url="https://www.pexels.com/video/ranch-gate-123/",
        provider="pexels",
        raw_metadata={
            "provider": "pexels",
            "pexels_asset": {
                "video_files": [
                    {
                        "file_type": "video/mp4",
                        "width": 1920,
                        "height": 1080,
                        "link": "https://videos.pexels.com/video-files/ranch.mp4",
                    }
                ]
            },
        },
    )


class PexelsDownloadRunnerTests(unittest.TestCase):
    def test_pexels_candidate_uses_direct_download_branch(self) -> None:
        runner = DownloadRunner(FakeBrowser())
        runner.running = True
        runner.output_dir = None
        runner._active_candidate = make_pexels_candidate()

        with patch.object(runner, "_start_direct_provider_download_attempt") as fake_start:
            runner._start_active_download_attempt()

        fake_start.assert_called_once_with("pexels")
        self.assertEqual(runner.browser.loaded_urls, [])

    def test_filename_from_direct_url_keeps_extension(self) -> None:
        self.assertEqual(
            filename_from_url("https://videos.pexels.com/video-files/ranch.mp4?token=x", "stock-video"),
            "ranch.mp4",
        )
        self.assertEqual(
            filename_from_url("https://images.pexels.com/photos/123", "photos"),
            "stock_asset.jpg",
        )


if __name__ == "__main__":
    unittest.main()
