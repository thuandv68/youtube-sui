from __future__ import annotations

import csv
import unittest
from pathlib import Path

from providers.stock.pixabay.query_builder import (
    PIXABAY_MAX_QUERY_LENGTH,
    build_pixabay_query,
    clamp_query_length,
    extract_keywords,
)


EXAMPLES_CSV = Path(__file__).resolve().parents[1] / "examples" / "csv_input_full.csv"


class PixabayQueryBuilderTests(unittest.TestCase):
    def test_never_exceeds_pixabay_limit(self) -> None:
        long_query = (
            "Shot 1: candles reveal a crowded medieval feast hall. Shot 2: servants carry "
            "platters past anxious nobles, slow tracking shot, lavish mood."
        )
        self.assertGreater(len(long_query), PIXABAY_MAX_QUERY_LENGTH)
        self.assertLessEqual(len(build_pixabay_query(long_query)), PIXABAY_MAX_QUERY_LENGTH)

    def test_drops_shot_markers_and_camera_words(self) -> None:
        query = "Shot 1: a medieval castle over fields. Shot 2: workers at the gate, slow documentary camera."
        keywords = extract_keywords(query)
        for noise in ("shot", "slow", "documentary", "camera"):
            self.assertNotIn(noise, keywords)
        for wanted in ("medieval", "castle", "fields", "workers", "gate"):
            self.assertIn(wanted, keywords)

    def test_keeps_word_order_and_drops_duplicates(self) -> None:
        self.assertEqual(
            extract_keywords("medieval castle and medieval river castle"),
            ["medieval", "castle", "river"],
        )

    def test_short_keyword_query_survives_mostly_intact(self) -> None:
        self.assertEqual(build_pixabay_query("mountain landscape fog"), "mountain landscape fog")

    def test_clamp_cuts_on_word_boundary(self) -> None:
        clamped = clamp_query_length("word " * 40)
        self.assertLessEqual(len(clamped), PIXABAY_MAX_QUERY_LENGTH)
        self.assertFalse(clamped.endswith("wor"))

    def test_falls_back_to_raw_query_when_no_keyword_left(self) -> None:
        # Query toàn stopword/từ nhiễu -> vẫn phải trả về gì đó để search, không rỗng.
        self.assertNotEqual(build_pixabay_query("the and of with"), "")

    def test_empty_query_stays_empty(self) -> None:
        self.assertEqual(build_pixabay_query("   "), "")

    def test_every_row_in_real_csv_fits_the_limit(self) -> None:
        """CSV thật có 57% row vượt 100 ký tự - sau khi build phải hết vượt."""
        with EXAMPLES_CSV.open(encoding="utf-8-sig") as handle:
            queries = [row["visual_query"] for row in csv.DictReader(handle) if row.get("visual_query")]
        self.assertTrue(queries, "CSV mẫu phải có dữ liệu để test")
        for query in queries:
            built = build_pixabay_query(query)
            self.assertLessEqual(len(built), PIXABAY_MAX_QUERY_LENGTH, f"query quá dài: {built}")
            self.assertTrue(built.strip(), f"query rỗng từ: {query}")


if __name__ == "__main__":
    unittest.main()
