from __future__ import annotations

import csv
import tempfile
import unittest
from pathlib import Path

from features.footage.project.beat_csv_writer import update_beat_asset_usage
from features.footage.domain.models import StockCandidate
from features.footage.domain.source_provider import resolve_source_provider
from features.footage.storage.asset_library import AssetLibrary


class BeatCsvWriterTests(unittest.TestCase):
    def test_adds_provider_and_path_columns(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            csv_path = Path(tmp) / "script.csv"
            csv_path.write_text(
                "beat_id,asset_id,itemType,visual_query,main_idea,avoid\n"
                "B001,B001_A01,footage,test query,,\n"
                "B001,B001_A02,footage,second query,,\n",
                encoding="utf-8-sig",
            )

            update_beat_asset_usage(
                csv_path,
                row_number=3,
                beat_id="B001_A02",
                asset_id="B001_A02",
                provider="envato",
                path="0830_cfo/footage/B001_A02_test.mov",
            )

            with csv_path.open("r", encoding="utf-8-sig", newline="") as handle:
                rows = list(csv.DictReader(handle))

            self.assertEqual(rows[0]["provider"], "")
            self.assertEqual(rows[0]["path"], "")
            self.assertEqual(rows[1]["provider"], "envato")
            self.assertEqual(rows[1]["path"], "0830_cfo/footage/B001_A02_test.mov")


class AssetPersistenceThumbnailTests(unittest.TestCase):
    def test_thumbnail_fetch_still_runs_when_database_save_disabled(self) -> None:
        from features.footage.application.asset_persistence import AssetPersistence

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            csv_path = tmp_path / "script.csv"
            csv_path.write_text(
                "beat_id,asset_id,itemType,visual_query,main_idea,avoid,provider,path\n"
                "B001,B001_A01,footage,test query,,envato,,\n",
                encoding="utf-8-sig",
            )
            asset_path = tmp_path / "B001_A01_asset.mp4"
            asset_path.write_bytes(b"video")
            candidate = StockCandidate(
                candidate_id="cand_1",
                source_row_id="row_1",
                source_row_number=2,
                beat_id="B001_A01",
                asset_id="B001_A01",
                main_idea="",
                visual_query="asset",
                avoid="",
                search_query="asset",
                title="Asset Title",
                item_url="https://app.envato.com/search/footage/abc-123",
                thumbnail_url="https://example.com/thumb.jpg",
            )
            persistence = AssetPersistence(lambda *_: None, lambda *_: None)
            calls: list[tuple[StockCandidate, Path, Path, bool]] = []

            def fake_start_thumbnail_fetch(candidate_arg, asset_path_arg, csv_path_arg, update_database=True):
                calls.append((candidate_arg, asset_path_arg, csv_path_arg, update_database))

            persistence._start_thumbnail_fetch = fake_start_thumbnail_fetch  # type: ignore[method-assign]
            persistence.register_downloaded_asset(
                candidate,
                [asset_path],
                csv_path,
                save_to_database=False,
            )

        self.assertEqual(len(calls), 1)
        self.assertIs(calls[0][0], candidate)
        self.assertEqual(calls[0][1], asset_path)
        self.assertEqual(calls[0][2], csv_path)
        self.assertFalse(calls[0][3])


class AssetLibraryTests(unittest.TestCase):
    def test_resolve_source_provider_prefers_candidate_provider(self) -> None:
        candidate = StockCandidate(
            candidate_id="cand_1",
            source_row_id="row_1",
            source_row_number=2,
            beat_id="B001",
            main_idea="",
            visual_query="asset",
            avoid="",
            search_query="asset",
            title="Asset Title",
            item_url="https://videos.pexels-cdn.com/video-files/123/video.mp4",
            raw_metadata={"provider": "envato"},
            provider="pexels",
        )

        self.assertEqual(resolve_source_provider(candidate), "pexels")

    def test_resolve_source_provider_falls_back_to_raw_metadata_provider(self) -> None:
        candidate = StockCandidate(
            candidate_id="cand_1",
            source_row_id="row_1",
            source_row_number=2,
            beat_id="B001",
            main_idea="",
            visual_query="asset",
            avoid="",
            search_query="asset",
            title="Asset Title",
            item_url="https://cdn.example.com/video.mp4",
            raw_metadata={"provider": "pixabay.com"},
        )

        self.assertEqual(resolve_source_provider(candidate), "pixabay")

    def test_resolve_source_provider_detects_domain_as_last_fallback(self) -> None:
        candidate = StockCandidate(
            candidate_id="cand_1",
            source_row_id="row_1",
            source_row_number=2,
            beat_id="B001",
            main_idea="",
            visual_query="asset",
            avoid="",
            search_query="asset",
            title="Asset Title",
            item_url="https://www.pexels.com/video/tiger-running-12345/",
        )

        self.assertEqual(resolve_source_provider(candidate), "pexels")

    def test_upserts_downloaded_asset_by_source_url(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "CFO Economics"
            video_dir = root / "0830_cfo"
            footage_dir = video_dir / "footage"
            footage_dir.mkdir(parents=True)
            csv_path = video_dir / "script.csv"
            csv_path.write_text("beat_id,itemType,visual_query,main_idea,avoid\n", encoding="utf-8")
            asset_path = footage_dir / "B001_asset.mov"
            asset_path.write_bytes(b"video")
            db_path = Path(tmp) / "asset_library.sqlite3"

            candidate = StockCandidate(
                candidate_id="cand_1",
                source_row_id="row_1",
                source_row_number=2,
                beat_id="B001",
                main_idea="",
                visual_query="asset",
                avoid="",
                search_query="asset",
                title="Asset Title",
                item_url="https://app.envato.com/search/footage/abc-123?term=x",
            )

            library = AssetLibrary(db_path)
            try:
                record = library.upsert_downloaded_asset(
                    candidate=candidate,
                    csv_path=csv_path,
                    asset_path=asset_path,
                )
                found = library.find_by_source("envato", "https://app.envato.com/search/footage/abc-123")
            finally:
                library.close()

            self.assertEqual(record.relative_path, "0830_cfo/footage/B001_asset.mov")
            self.assertIsNotNone(found)
            self.assertTrue(found.absolute_path.is_file())

    def test_existing_source_url_updates_to_new_downloaded_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "CFO Economics"
            video_dir = root / "0830_cfo"
            footage_dir = video_dir / "footage"
            footage_dir.mkdir(parents=True)
            csv_path = video_dir / "script.csv"
            csv_path.write_text("beat_id,itemType,visual_query,main_idea,avoid\n", encoding="utf-8")
            old_asset_path = footage_dir / "B001_old.mov"
            new_asset_path = footage_dir / "B001_new.mov"
            old_asset_path.write_bytes(b"old")
            new_asset_path.write_bytes(b"new asset")
            db_path = Path(tmp) / "asset_library.sqlite3"
            source_url = "https://app.envato.com/search/footage/abc-123?term=x"

            candidate = StockCandidate(
                candidate_id="cand_1",
                source_row_id="row_1",
                source_row_number=2,
                beat_id="B001",
                main_idea="",
                visual_query="asset",
                avoid="",
                search_query="asset",
                title="Asset Title",
                item_url=source_url,
            )

            library = AssetLibrary(db_path)
            try:
                library.upsert_downloaded_asset(
                    candidate=candidate,
                    csv_path=csv_path,
                    asset_path=old_asset_path,
                )
                old_asset_path.unlink()
                record = library.upsert_downloaded_asset(
                    candidate=candidate,
                    csv_path=csv_path,
                    asset_path=new_asset_path,
                )
                found = library.find_by_source("envato", "https://app.envato.com/search/footage/abc-123")
            finally:
                library.close()

            self.assertEqual(record.relative_path, "0830_cfo/footage/B001_new.mov")
            self.assertIsNotNone(found)
            self.assertEqual(found.relative_path, "0830_cfo/footage/B001_new.mov")
            self.assertTrue(found.absolute_path.is_file())


if __name__ == "__main__":
    unittest.main()
