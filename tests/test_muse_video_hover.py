from __future__ import annotations

import unittest

from providers.muse import dom_scripts


class MuseVideoHoverScriptTests(unittest.TestCase):
    def test_hover_targets_only_video_wrappers_without_source(self) -> None:
        script = dom_scripts.hover_missing_video_js("batch-key")

        self.assertIn('querySelectorAll("[data-hatch-video-wrapper]")', script)
        self.assertIn("video.currentSrc || video.src", script)
        self.assertIn('scrollIntoView({ block: "center", inline: "center" })', script)
        self.assertIn('new PointerEvent(type', script)
        self.assertIn('new MouseEvent(type', script)
        self.assertIn('new Set([target, wrapper])', script)
        self.assertIn('const key = "batch-key"', script)

    def test_hover_key_is_json_escaped(self) -> None:
        script = dom_scripts.hover_missing_video_js('quote"\\key')

        self.assertIn('const key = "quote\\"\\\\key"', script)


if __name__ == "__main__":
    unittest.main()
