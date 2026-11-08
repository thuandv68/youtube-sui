from __future__ import annotations

import unittest

from features.footage.domain.models import SearchInputRow
from features.footage.domain.source_provider import detect_source_provider, normalize_source_provider
from providers.stock.dvids.candidate_mapper import map_dvids_candidates
from providers.stock.dvids.download_selector import select_dvids_download_url


class DvidsProviderTests(unittest.TestCase):
    def _row(self, item_type: str) -> SearchInputRow:
        return SearchInputRow(
            row_id="row-1", row_number=1, beat_id="B001", main_idea="tank",
            visual_query="M3 Stuart tank", avoid="game", item_type=item_type, provider="dvids",
        )

    def test_maps_image_and_selects_original(self) -> None:
        original = "https://d34w7g4gy10iej.cloudfront.net/photos/1102/366678.jpg"
        response = {"results": [{
            "id": "image:366678", "title": "Tanks", "type": "image",
            "url": "https://www.dvidshub.net/image/366678/tanks",
            "thumbnail": "https://example.test/thumb.jpg",
            "_asset_detail": {
                "id": "image:366678", "title": "Tanks", "type": "image",
                "url": "https://www.dvidshub.net/image/366678/tanks",
                "image": original, "thumbnail": "https://example.test/thumb.jpg",
                "description": "A tank in the field.", "virin": "110130-M-4471M-045",
            },
        }]}
        candidates = map_dvids_candidates(response, self._row("photos"))
        self.assertEqual(len(candidates), 1)
        self.assertEqual(candidates[0].provider, "dvids")
        self.assertEqual(candidates[0].item_type, "photos")
        self.assertEqual(select_dvids_download_url(candidates[0]), original)

    def test_video_prefers_resolution_closest_to_1080p(self) -> None:
        hd = "https://example.test/1080.mp4"
        response = {"results": [{
            "id": "video:1", "title": "Tank training", "type": "video",
            "url": "https://www.dvidshub.net/video/1/tank-training",
            "_asset_detail": {
                "id": "video:1", "title": "Tank training", "type": "video",
                "url": "https://www.dvidshub.net/video/1/tank-training", "duration": 60,
                "thumbnail": {"url": "https://example.test/thumb.jpg"},
                "files": [
                    {"src": "https://example.test/720.mp4", "type": "video/mp4", "width": 1280, "height": 720, "bitrate": 3000},
                    {"src": hd, "type": "video/mp4", "width": 1920, "height": 1080, "bitrate": 8000},
                    {"src": "https://example.test/4k.mp4", "type": "video/mp4", "width": 3840, "height": 2160, "bitrate": 20000},
                ],
            },
        }]}
        candidates = map_dvids_candidates(response, self._row("stock-video"))
        self.assertEqual(len(candidates), 1)
        self.assertEqual(select_dvids_download_url(candidates[0]), hd)

    def test_extracts_exact_asset_id_from_beatmap_query(self) -> None:
        from providers.stock.dvids.provider import extract_exact_dvids_asset_id
        self.assertEqual(extract_exact_dvids_asset_id("DVIDS image 3473961 \u201cJavelin\u201d (2017) \u2014 close-up"), "image:3473961")
        self.assertEqual(extract_exact_dvids_asset_id("DVIDS video 960205 \u2014 Marine firing"), "video:960205")
        self.assertEqual(extract_exact_dvids_asset_id("https://www.dvidshub.net/video/960205/marine"), "video:960205")
        self.assertEqual(extract_exact_dvids_asset_id("M3 Stuart tank"), "")

    def test_exact_video_skips_duration_filter(self) -> None:
        response = {"results": [{"id": "video:2", "_asset_detail": {
            "id": "video:2", "title": "Javelin live fire", "type": "video",
            "url": "https://www.dvidshub.net/video/2/x", "duration": 67,
            "files": [{"src": "https://example.test/1080.mp4", "type": "video/mp4", "width": 1920, "height": 1080}],
        }}]}
        row = self._row("stock-video"); row.min_media_length, row.max_media_length = "8", "15"
        self.assertEqual(len(map_dvids_candidates(response, row)), 0)
        self.assertEqual(len(map_dvids_candidates(response, row, check_duration=False)), 1)

    def test_provider_aliases_and_domain_detection(self) -> None:
        self.assertEqual(normalize_source_provider("DVIDS Hub"), "dvids")
        self.assertEqual(detect_source_provider("https://media.dvidshub.net/video/file.mp4"), "dvids")


if __name__ == "__main__":
    unittest.main()
