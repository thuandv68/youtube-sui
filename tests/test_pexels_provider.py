from __future__ import annotations

import unittest

from features.footage.domain.models import SearchInputRow
from providers.stock.pexels.candidate_mapper import map_pexels_candidates
from providers.stock.pexels.download_selector import select_pexels_download_url


class PexelsCandidateMapperTests(unittest.TestCase):
    def test_maps_video_and_filters_duration_then_selects_1080p(self) -> None:
        row = SearchInputRow(
            row_id="row_1",
            row_number=2,
            beat_id="B001",
            main_idea="",
            visual_query="tiger running",
            avoid="",
            item_type="stock-video",
            min_media_length="10",
            max_media_length="30",
        )
        raw = {
            "videos": [
                {
                    "id": 1,
                    "url": "https://www.pexels.com/video/short-clip-1/",
                    "duration": 5,
                    "video_files": [{"file_type": "video/mp4", "width": 1920, "height": 1080, "link": "short.mp4"}],
                },
                {
                    "id": 2,
                    "url": "https://www.pexels.com/video/tiger-running-2/",
                    "duration": 20,
                    "image": "thumb.jpg",
                    "user": {"name": "Jane", "url": "https://www.pexels.com/@jane"},
                    "video_files": [
                        {"file_type": "video/mp4", "quality": "hd", "width": 1280, "height": 720, "link": "720.mp4"},
                        {"file_type": "video/mp4", "quality": "hd", "width": 1920, "height": 1080, "link": "1080.mp4"},
                    ],
                },
            ]
        }

        candidates = map_pexels_candidates(raw, row, limit=10)

        self.assertEqual(len(candidates), 1)
        self.assertEqual(candidates[0].provider, "pexels")
        self.assertEqual(candidates[0].duration, "20")
        self.assertEqual(select_pexels_download_url(candidates[0]), "1080.mp4")

    def test_maps_photo_and_selects_original_src(self) -> None:
        row = SearchInputRow(
            row_id="row_1",
            row_number=2,
            beat_id="B002",
            main_idea="",
            visual_query="castle",
            avoid="",
            item_type="photos",
        )
        raw = {
            "photos": [
                {
                    "id": 10,
                    "url": "https://www.pexels.com/photo/stone-castle-10/",
                    "alt": "Stone Castle",
                    "photographer": "John",
                    "photographer_url": "https://www.pexels.com/@john",
                    "src": {
                        "original": "original.jpg",
                        "landscape": "landscape.jpg",
                    },
                }
            ]
        }

        candidates = map_pexels_candidates(raw, row, limit=10)

        self.assertEqual(len(candidates), 1)
        self.assertEqual(candidates[0].title, "Stone Castle")
        self.assertEqual(candidates[0].thumbnail_url, "landscape.jpg")
        self.assertEqual(select_pexels_download_url(candidates[0]), "original.jpg")


if __name__ == "__main__":
    unittest.main()
