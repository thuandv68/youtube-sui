from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from features.footage.storage.thumbnail_saver import save_asset_thumbnail

# 1x1 px JPEG (valid minimal image bytes) để test nhánh resize bằng Pillow.
_TINY_JPEG_BYTES = bytes.fromhex(
    "ffd8ffe000104a46494600010100000100010000ffdb004300030202020202"
    "03020202030303030406040404040408060606080b0a0b0b0a0a0b0f0e1010"
    "0e12100b0b141c161d19171d171818ffc9000b080001000101011100ffcc00"
    "06001005050100ffda0008010100003f00d2cf20ffd9"
)


class ThumbnailSaverTests(unittest.TestCase):
    def test_returns_none_when_url_is_empty(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            asset_path = Path(tmp) / "B001_asset.mp4"
            asset_path.write_bytes(b"video")
            self.assertIsNone(save_asset_thumbnail("", asset_path))

    def test_downloads_and_saves_thumbnail_next_to_asset(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            asset_path = Path(tmp) / "footage" / "B001_asset.mp4"
            asset_path.parent.mkdir(parents=True)
            asset_path.write_bytes(b"video")

            with patch("features.footage.storage.thumbnail_saver._download_bytes", return_value=_TINY_JPEG_BYTES):
                thumb_path = save_asset_thumbnail("https://images.pexels.com/thumb.jpg", asset_path)

            self.assertIsNotNone(thumb_path)
            self.assertEqual(thumb_path.parent.name, "thumbs")
            self.assertEqual(thumb_path.name, "B001_asset.jpg")
            self.assertTrue(thumb_path.is_file())
            self.assertGreater(thumb_path.stat().st_size, 0)

    def test_returns_none_when_download_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            asset_path = Path(tmp) / "B001_asset.mp4"
            asset_path.write_bytes(b"video")

            with patch("features.footage.storage.thumbnail_saver._download_bytes", return_value=b""):
                thumb_path = save_asset_thumbnail("https://images.pexels.com/thumb.jpg", asset_path)

            self.assertIsNone(thumb_path)

    def test_returns_none_for_non_image_bytes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            asset_path = Path(tmp) / "B001_asset.mp4"
            asset_path.write_bytes(b"video")

            with patch("features.footage.storage.thumbnail_saver._download_bytes", return_value=b"not an image"):
                thumb_path = save_asset_thumbnail("https://images.pexels.com/thumb.jpg", asset_path)

            self.assertIsNone(thumb_path)


if __name__ == "__main__":
    unittest.main()
