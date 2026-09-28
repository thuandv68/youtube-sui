from __future__ import annotations

import unittest
from pathlib import Path

from infrastructure.downloads.accelerated_downloader import (
    ARIA2_CONNECTIONS,
    ARIA2_SINGLE_CONNECTION,
    AcceleratedDownloader,
    AcceleratedDownloadRequest,
)
from features.footage.application.download_utils import requires_single_connection


class SingleConnectionHostTests(unittest.TestCase):
    """Mot so image hosts khong on voi nhieu range request song song."""

    def test_pixabay_photo_url_needs_single_connection(self) -> None:
        self.assertTrue(requires_single_connection("https://pixabay.com/get/g0769b63e_1280.jpg"))
        self.assertTrue(requires_single_connection("https://www.pixabay.com/get/x.jpg"))

    def test_pixabay_cdn_keeps_parallel_connections(self) -> None:
        self.assertFalse(
            requires_single_connection("https://cdn.pixabay.com/video/2019/04/01/22512_medium.mp4")
        )

    def test_other_providers_keep_parallel_connections(self) -> None:
        for url in (
            "https://images.pexels.com/photos/13757248/pexels-photo-13757248.jpeg",
            "https://videos.pexels.com/video-files/ranch.mp4",
            "https://elements.envato.com/item/file.zip",
            "",
        ):
            self.assertFalse(requires_single_connection(url), url)


class Aria2ArgsTests(unittest.TestCase):
    def _connection_args(self, max_connections: int) -> list[str]:
        request = AcceleratedDownloadRequest(
            beat="B021",
            title="t",
            url="https://pixabay.com/get/x.jpg",
            output_dir=Path("."),
            filename="x.jpg",
            detail_url="https://pixabay.com/photos/x-1/",
            max_connections=max_connections,
        )
        args = AcceleratedDownloader()._build_args(request)
        return [arg for arg in args if arg.startswith(("--split=", "--max-connection-per-server="))]

    def test_single_connection_request_builds_split_1(self) -> None:
        self.assertEqual(
            sorted(self._connection_args(ARIA2_SINGLE_CONNECTION)),
            ["--max-connection-per-server=1", "--split=1"],
        )

    def test_default_request_keeps_parallel_split(self) -> None:
        self.assertEqual(
            sorted(self._connection_args(ARIA2_CONNECTIONS)),
            [f"--max-connection-per-server={ARIA2_CONNECTIONS}", f"--split={ARIA2_CONNECTIONS}"],
        )

    def test_invalid_value_falls_back_to_at_least_one(self) -> None:
        self.assertEqual(sorted(self._connection_args(0)), ["--max-connection-per-server=4", "--split=4"])


if __name__ == "__main__":
    unittest.main()
