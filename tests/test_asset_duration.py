"""Kiem tra duration_seconds duoc luu vao DB cho ca 3 provider.

Envato lay duration tu trang detail (JS `detailMetadata()` -> raw_metadata.detail_metadata),
Pexels/Pixabay lay tu response API. Ca 3 deu di qua cung 1 duong: AssetLibrary doc
`detail_metadata.duration_seconds`, fallback sang `candidate.duration`.
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from features.footage.domain.models import StockCandidate
from features.footage.storage.asset_library import AssetLibrary, parse_duration_seconds


def make_candidate(*, provider: str, item_url: str, detail_metadata: dict, duration: str = "") -> StockCandidate:
    return StockCandidate(
        candidate_id=f"{provider}_1",
        source_row_id="row_1",
        source_row_number=2,
        beat_id="B001",
        main_idea="",
        visual_query="tiger walking",
        avoid="",
        search_query="tiger walking",
        title="Tiger on a Walk",
        item_url=item_url,
        item_type="stock-video",
        duration=duration,
        provider=provider,
        raw_metadata={"provider": provider, "detail_metadata": detail_metadata},
    )


class ParseDurationTests(unittest.TestCase):
    def test_accepts_number_from_api(self) -> None:
        self.assertEqual(parse_duration_seconds(14), 14.0)
        self.assertEqual(parse_duration_seconds(20.5), 20.5)

    def test_accepts_clock_format_from_envato_card(self) -> None:
        self.assertEqual(parse_duration_seconds("0:14"), 14.0)
        self.assertEqual(parse_duration_seconds("1:30"), 90.0)

    def test_accepts_seconds_text_from_envato_detail(self) -> None:
        self.assertEqual(parse_duration_seconds("14 seconds"), 14.0)

    def test_returns_none_for_empty(self) -> None:
        self.assertIsNone(parse_duration_seconds(""))
        self.assertIsNone(parse_duration_seconds(None))


class DurationSavedToDbTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.channel = root / "CFO Economics"
        project = self.channel / "0903_test"
        footage = project / "footage"
        footage.mkdir(parents=True)
        self.asset = footage / "B001-tiger.mp4"
        self.asset.write_bytes(b"x" * 2048)
        self.csv_path = project / "beat.csv"
        self.csv_path.write_text("beat_id\nB001\n", encoding="utf-8")
        self.library = AssetLibrary(db_path=root / "test.sqlite3")

    def tearDown(self) -> None:
        self.library.close()
        self.tmp.cleanup()

    def _saved_duration(self, candidate: StockCandidate) -> float | None:
        self.library.upsert_downloaded_asset(
            candidate=candidate,
            csv_path=self.csv_path,
            asset_path=self.asset,
        )
        row = self.library.conn.execute(
            "SELECT duration_seconds FROM assets ORDER BY id DESC LIMIT 1"
        ).fetchone()
        return row["duration_seconds"]

    def test_envato_duration_from_detail_page(self) -> None:
        """Trang detail Envato tra ve so giay (JS da parse "14 seconds" -> 14)."""
        candidate = make_candidate(
            provider="envato",
            item_url="https://elements.envato.com/tiger-on-a-walk-ABC123",
            detail_metadata={"title": "Tiger on a Walk", "description": "", "duration_seconds": 14},
        )
        self.assertEqual(self._saved_duration(candidate), 14.0)

    def test_pexels_duration_from_api(self) -> None:
        candidate = make_candidate(
            provider="pexels",
            item_url="https://www.pexels.com/video/tiger-123/",
            detail_metadata={"title": "Tiger", "description": "", "duration_seconds": 20},
            duration="20",
        )
        self.assertEqual(self._saved_duration(candidate), 20.0)

    def test_pixabay_duration_from_api(self) -> None:
        candidate = make_candidate(
            provider="pixabay",
            item_url="https://pixabay.com/videos/id-22512/",
            detail_metadata={"title": "Tiger", "description": "tiger, animal", "duration_seconds": 18},
            duration="18",
        )
        self.assertEqual(self._saved_duration(candidate), 18.0)

    def test_falls_back_to_candidate_duration_when_detail_missing(self) -> None:
        """Khong lay duoc duration o trang detail thi dung duration tren card."""
        candidate = make_candidate(
            provider="envato",
            item_url="https://elements.envato.com/tiger-fallback",
            detail_metadata={"title": "Tiger", "description": ""},
            duration="0:14",
        )
        self.assertEqual(self._saved_duration(candidate), 14.0)

    def test_photo_has_no_duration(self) -> None:
        candidate = make_candidate(
            provider="pixabay",
            item_url="https://pixabay.com/photos/castle-1/",
            detail_metadata={"title": "Castle", "description": "", "duration_seconds": None},
        )
        candidate.item_type = "photos"
        self.assertIsNone(self._saved_duration(candidate))


if __name__ == "__main__":
    unittest.main()
