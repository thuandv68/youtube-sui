from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from features.footage.project.csv_loader import CsvLoadError, load_search_input_csv
from features.footage.domain.source_provider import normalize_source_provider


class CsvLoaderTests(unittest.TestCase):
    def test_loads_required_search_columns_without_optional_output_columns(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            csv_path = Path(tmp) / "required.csv"
            csv_path.write_text(
                "".join([
                    "asset_id,item_type,main_idea,visual_query,avoid\n",
                    "B001_A01,footage,Ranch sale,Aerial ranch gate,people\n",
                ]),
                encoding="utf-8",
            )

            rows = load_search_input_csv(csv_path)

        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].asset_id, "B001_A01")
        self.assertEqual(rows[0].beat_id, "B001_A01")
        self.assertEqual(rows[0].item_type, "stock-video")
        self.assertEqual(rows[0].main_idea, "Ranch sale")
        self.assertEqual(rows[0].script, "")
        self.assertEqual(rows[0].visual_query, "Aerial ranch gate")
        self.assertEqual(rows[0].avoid, "people")
        self.assertEqual(rows[0].provider, "")
        self.assertEqual(rows[0].path, "")

    def test_requires_base_search_columns(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            csv_path = Path(tmp) / "missing_base_columns.csv"
            csv_path.write_text("visual_query\nAerial ranch gate\n", encoding="utf-8")

            with self.assertRaises(CsvLoadError) as context:
                load_search_input_csv(csv_path)

        message = str(context.exception)
        self.assertIn("asset_id", message)
        self.assertIn("item_type", message)
        self.assertIn("avoid", message)

    def test_loads_optional_provider_and_path_columns(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            csv_path = Path(tmp) / "with_provider_path.csv"
            csv_path.write_text(
                "".join([
                    "asset_id,item_type,main_idea,visual_query,avoid,provider,path\n",
                    "B001_A01,image,Ranch sale,Ranch gate photo,logo,pexels,old/path.jpg\n",
                ]),
                encoding="utf-8",
            )

            rows = load_search_input_csv(csv_path)

        self.assertEqual(rows[0].item_type, "photos")
        self.assertEqual(rows[0].provider, "pexels")
        self.assertEqual(rows[0].path, "old/path.jpg")

    def test_path_column_does_not_override_provider(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            csv_path = Path(tmp) / "sample_like.csv"
            csv_path.write_text(
                "".join([
                    "beat_id,asset_id,itemType,main_idea,visual_query,avoid,script,provider,path\n",
                    "B001,B001_A01,footage,Ranch sale,Aerial ranch gate,people,ignored script,envato,pixabay\n",
                    "B002,B002_A01,image,Ranch sale,Ranch gate photo,logo,ignored script,,pexels\n",
                ]),
                encoding="utf-8",
            )

            rows = load_search_input_csv(csv_path)

        self.assertEqual(rows[0].asset_id, "B001_A01")
        self.assertEqual(rows[0].provider, "envato")
        self.assertEqual(rows[0].path, "pixabay")
        self.assertEqual(rows[0].script, "")
        self.assertEqual(rows[1].provider, "")
        self.assertEqual(rows[1].path, "pexels")

    def test_skips_veo3_rows(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            csv_path = Path(tmp) / "with_veo3.csv"
            csv_path.write_text(
                "".join([
                    "asset_id,item_type,visual_query,avoid\n",
                    "B001_A01,veo3,generate this,no text\n",
                    "B001_A02,footage,find this,no text\n",
                ]),
                encoding="utf-8",
            )

            rows = load_search_input_csv(csv_path)

        self.assertEqual([row.asset_id for row in rows], ["B001_A02"])

    def test_normalizes_provider_aliases_only_from_provider_value(self) -> None:
        self.assertEqual(normalize_source_provider("pexel"), "pexels")
        self.assertEqual(normalize_source_provider("pixapay"), "pixabay")
        self.assertEqual(normalize_source_provider("0903/footage/B001.mp4"), "")


if __name__ == "__main__":
    unittest.main()
