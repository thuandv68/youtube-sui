from __future__ import annotations

import unittest

from features.footage.domain.models import SearchInputRow
from features.footage.domain.source_provider import detect_source_provider, infer_search_provider, normalize_source_provider
from providers.stock.wikimedia.candidate_mapper import map_wikimedia_candidates
from providers.stock.wikimedia.client import extract_exact_file_title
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


if __name__ == "__main__":
    unittest.main()
