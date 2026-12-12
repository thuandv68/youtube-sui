from __future__ import annotations

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import MagicMock, patch
from urllib.error import HTTPError

from features.footage.domain.models import SearchInputRow
from features.footage.domain.source_provider import detect_source_provider, infer_search_provider, normalize_source_provider
from infrastructure.downloads.accelerated_downloader import AcceleratedDownloadRequest
from infrastructure.downloads.direct_downloader import (
    DirectDownloader,
    WIKIMEDIA_REQUEST_LOCK as DOWNLOAD_REQUEST_LOCK,
    _is_wikimedia_url,
)
from providers.stock.wikimedia.candidate_mapper import map_wikimedia_candidates
from providers.stock.wikimedia.client import (
    WIKIMEDIA_REQUEST_LOCK as API_REQUEST_LOCK,
    _request_json,
    extract_exact_file_title,
)
from providers.stock.wikimedia.download_selector import select_wikimedia_download_url


class WikimediaProviderTest(unittest.TestCase):
    def setUp(self) -> None:
        self.row = SearchInputRow(
            row_id="row_test",
            row_number=2,
            beat_id="B001",
            asset_id="B001",
            main_idea="",
            visual_query="M3 Stuart 1941",
            avoid="no model",
            item_type="photos",
            provider="wikimedia",
        )

    def test_extract_exact_file_title_from_beatmap_query(self) -> None:
        query = "Wikimedia Commons File:M3-light-tank-tennessee-maneuvers.jpg — M3 light tank"
        self.assertEqual(
            extract_exact_file_title(query),
            "File:M3-light-tank-tennessee-maneuvers.jpg",
        )
        self.assertEqual(extract_exact_file_title("M3 Stuart tank 1941"), "")

    def test_map_candidate_preserves_license_and_original_url(self) -> None:
        response = {
            "query": {
                "pages": [
                    {
                        "pageid": 42,
                        "title": "File:Example tank.jpg",
                        "imageinfo": [
                            {
                                "url": "https://upload.wikimedia.org/example/Example_tank.jpg",
                                "thumburl": "https://upload.wikimedia.org/example/1920px-Example_tank.jpg",
                                "width": 3000,
                                "height": 2000,
                                "size": 2_097_152,
                                "mime": "image/jpeg",
                                "extmetadata": {
                                    "ImageDescription": {"value": "<p>Historic <b>tank</b> photograph</p>"},
                                    "Artist": {"value": "Example Author"},
                                    "LicenseShortName": {"value": "CC BY-SA 4.0"},
                                    "LicenseUrl": {"value": "https://creativecommons.org/licenses/by-sa/4.0/"},
                                },
                            }
                        ],
                    }
                ]
            }
        }
        candidates = map_wikimedia_candidates(response, self.row, limit=1)
        self.assertEqual(len(candidates), 1)
        candidate = candidates[0]
        asset = candidate.raw_metadata["wikimedia_asset"]
        self.assertEqual(candidate.provider, "wikimedia")
        self.assertEqual(candidate.title, "Example tank.jpg")
        self.assertEqual(asset["description"], "Historic tank photograph")
        self.assertEqual(asset["license"], "CC BY-SA 4.0")
        self.assertEqual(candidate.file_size_mb, 2.0)
        self.assertEqual(select_wikimedia_download_url(candidate), asset["download_url"])
        self.assertIn("1920px-", select_wikimedia_download_url(candidate))

    def test_provider_aliases_and_domains(self) -> None:
        self.assertEqual(normalize_source_provider("Wikimedia Commons"), "wikimedia")
        self.assertEqual(
            infer_search_provider("", "Wikimedia Commons File:Example tank.jpg — historical photo"),
            "wikimedia",
        )
        self.assertEqual(
            detect_source_provider("https://upload.wikimedia.org/wikipedia/commons/a/a1/example.jpg"),
            "wikimedia",
        )

    def test_wikimedia_direct_download_waits_one_to_three_seconds_after_completion(self) -> None:
        with TemporaryDirectory() as temp_dir:
            request = AcceleratedDownloadRequest(
                beat="B001",
                title="Example",
                url="https://upload.wikimedia.org/example/image.jpg",
                output_dir=Path(temp_dir),
                filename="image.jpg",
                detail_url="https://commons.wikimedia.org/wiki/File:Example.jpg",
            )
            downloader = DirectDownloader(request)
            output_path = Path(temp_dir) / "image.jpg"

            with (
                patch.object(downloader, "_download_with_retries") as download,
                patch("infrastructure.downloads.direct_downloader.random.uniform", return_value=2.25) as uniform,
                patch("infrastructure.downloads.direct_downloader.time.sleep") as sleep,
                patch("infrastructure.downloads.direct_downloader.time.monotonic", return_value=123.0),
            ):
                completed_at = downloader._download_with_provider_throttle(output_path, 100.0)

            download.assert_called_once_with(output_path, 100.0)
            uniform.assert_called_once_with(1.0, 3.0)
            sleep.assert_called_once_with(2.25)
            self.assertEqual(completed_at, 123.0)

    def test_wikimedia_url_detection_does_not_match_lookalike_domain(self) -> None:
        self.assertTrue(_is_wikimedia_url("https://upload.wikimedia.org/a.jpg"))
        self.assertFalse(_is_wikimedia_url("https://upload.wikimedia.org.example.com/a.jpg"))

    def test_wikimedia_search_and_download_share_one_request_lock(self) -> None:
        self.assertIs(API_REQUEST_LOCK, DOWNLOAD_REQUEST_LOCK)

    def test_wikimedia_api_waits_one_to_three_seconds_after_request(self) -> None:
        response = MagicMock()
        response.read.return_value = b'{"query":{"pages":[]}}'
        response_context = MagicMock()
        response_context.__enter__.return_value = response

        with (
            patch("providers.stock.wikimedia.client.urlopen", return_value=response_context),
            patch("providers.stock.wikimedia.client.random.uniform", return_value=1.75) as uniform,
            patch("providers.stock.wikimedia.client.time.sleep") as sleep,
        ):
            payload = _request_json({"action": "query"}, 30)

        self.assertEqual(payload, {"query": {"pages": []}})
        uniform.assert_called_once_with(1.0, 3.0)
        sleep.assert_called_once_with(1.75)

    def test_wikimedia_api_retries_http_429_with_backoff(self) -> None:
        throttled = HTTPError(
            "https://commons.wikimedia.org/w/api.php",
            429,
            "Too Many Requests",
            {"Retry-After": "7"},
            None,
        )
        throttled.read = MagicMock(return_value=b"too many requests")
        response = MagicMock()
        response.read.return_value = b'{"query":{"pages":[]}}'
        response_context = MagicMock()
        response_context.__enter__.return_value = response

        with (
            patch(
                "providers.stock.wikimedia.client.urlopen",
                side_effect=[throttled, response_context],
            ) as urlopen,
            patch("providers.stock.wikimedia.client.random.uniform", return_value=1.25),
            patch("providers.stock.wikimedia.client.time.sleep") as sleep,
        ):
            payload = _request_json({"action": "query"}, 30)

        self.assertEqual(payload, {"query": {"pages": []}})
        self.assertEqual(urlopen.call_count, 2)
        self.assertEqual([call.args[0] for call in sleep.call_args_list], [7.0, 1.25, 1.25])


if __name__ == "__main__":
    unittest.main()
