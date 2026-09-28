from __future__ import annotations

import unittest

from features.footage.domain.models import SearchInputRow
from providers.stock.pixabay.candidate_mapper import map_pixabay_candidates
from providers.stock.pixabay.download_selector import select_pixabay_download_url


class PixabayCandidateMapperTests(unittest.TestCase):
    def test_maps_video_filters_duration_and_orientation_then_selects_1080p(self) -> None:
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
            "hits": [
                {
                    "id": 1,
                    "pageURL": "https://pixabay.com/videos/id-1/",
                    "duration": 5,
                    "tags": "tiger, animal, running",
                    "videos": {
                        "large": {"url": "large.mp4", "width": 1920, "height": 1080, "thumbnail": "large_thumb.jpg"},
                    },
                },
                {
                    "id": 2,
                    "pageURL": "https://pixabay.com/videos/id-2/",
                    "duration": 20,
                    "tags": "tiger, running, wildlife",
                    "videos": {
                        "large": {"url": "large.mp4", "width": 2562, "height": 1440, "thumbnail": "large_thumb.jpg"},
                        "medium": {"url": "medium.mp4", "width": 1920, "height": 1080, "thumbnail": "medium_thumb.jpg"},
                        "tiny": {"url": "tiny.mp4", "width": 640, "height": 360, "thumbnail": "tiny_thumb.jpg"},
                        "portrait": {"url": "portrait.mp4", "width": 720, "height": 1280, "thumbnail": "p_thumb.jpg"},
                    },
                },
            ]
        }

        candidates = map_pixabay_candidates(raw, row, limit=10)

        self.assertEqual(len(candidates), 1)
        self.assertEqual(candidates[0].provider, "pixabay")
        self.assertEqual(candidates[0].duration, "20")
        self.assertEqual(candidates[0].title, "Tiger Running Wildlife")
        self.assertEqual(candidates[0].thumbnail_url, "medium_thumb.jpg")
        self.assertIn("tiger", candidates[0].raw_metadata["detail_metadata"]["description"])
        self.assertEqual(select_pixabay_download_url(candidates[0]), "medium.mp4")

    def test_maps_photo_and_falls_back_to_large_image_url(self) -> None:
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
            "hits": [
                {
                    "id": 10,
                    "pageURL": "https://pixabay.com/photos/stone-castle-10/",
                    "tags": "stone, castle, medieval",
                    "webformatURL": "webformat.jpg",
                    "largeImageURL": "large.jpg",
                    "imageWidth": 3238,
                    "imageHeight": 2160,
                }
            ]
        }

        candidates = map_pixabay_candidates(raw, row, limit=10)

        self.assertEqual(len(candidates), 1)
        self.assertEqual(candidates[0].title, "Stone Castle")
        self.assertEqual(candidates[0].thumbnail_url, "webformat.jpg")
        # Key thường không có fullHDURL/imageURL -> fallback về largeImageURL.
        self.assertEqual(select_pixabay_download_url(candidates[0]), "large.jpg")

    def test_prefers_full_hd_url_when_available(self) -> None:
        row = SearchInputRow(
            row_id="row_1",
            row_number=2,
            beat_id="B003",
            main_idea="",
            visual_query="castle",
            avoid="",
            item_type="photos",
        )
        raw = {
            "hits": [
                {
                    "id": 11,
                    "pageURL": "https://pixabay.com/photos/stone-castle-11/",
                    "tags": "stone, castle",
                    "webformatURL": "webformat.jpg",
                    "largeImageURL": "large.jpg",
                    "fullHDURL": "fullhd.jpg",
                }
            ]
        }

        candidates = map_pixabay_candidates(raw, row, limit=10)

        self.assertEqual(select_pixabay_download_url(candidates[0]), "fullhd.jpg")

    def test_video_without_landscape_tier_is_dropped(self) -> None:
        row = SearchInputRow(
            row_id="row_1",
            row_number=2,
            beat_id="B004",
            main_idea="",
            visual_query="portrait clip",
            avoid="",
            item_type="stock-video",
        )
        raw = {
            "hits": [
                {
                    "id": 20,
                    "pageURL": "https://pixabay.com/videos/id-20/",
                    "duration": 15,
                    "tags": "portrait",
                    "videos": {
                        "large": {"url": "portrait.mp4", "width": 720, "height": 1280, "thumbnail": "p.jpg"},
                    },
                }
            ]
        }

        candidates = map_pixabay_candidates(raw, row, limit=10)

        self.assertEqual(candidates, [])


if __name__ == "__main__":
    unittest.main()
