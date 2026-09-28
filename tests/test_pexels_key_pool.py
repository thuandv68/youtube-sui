from __future__ import annotations

import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

from providers.stock.pexels.client import PexelsApiError, search_pexels_photos
from providers.stock.pexels.key_pool import (
    HOURLY_COOLDOWN_SECONDS,
    HOURLY_REQUEST_LIMIT,
    KeyState,
    PexelsKeyPool,
)
from providers.stock.shared.api_keys import mask_key, parse_api_keys


class ParseApiKeysTests(unittest.TestCase):
    def test_splits_lines_and_drops_blank_and_duplicate(self) -> None:
        self.assertEqual(parse_api_keys("  k1 \n\n k2 \n k1 \n"), ["k1", "k2"])

    def test_accepts_comma_separated_and_list(self) -> None:
        self.assertEqual(parse_api_keys("k1, k2;k3"), ["k1", "k2", "k3"])
        self.assertEqual(parse_api_keys(["k1", " k2 "]), ["k1", "k2"])

    def test_empty_value_gives_empty_list(self) -> None:
        self.assertEqual(parse_api_keys(""), [])
        self.assertEqual(parse_api_keys(None), [])

    def test_mask_key_hides_middle(self) -> None:
        masked = mask_key("ABCDEFGHIJKLMNOPQRST")
        self.assertIn("ABCDEF", masked)
        self.assertIn("QRST", masked)
        self.assertNotIn("GHIJKLMN", masked)


class MonthlyQuotaTests(unittest.TestCase):
    def test_unknown_quota_is_available(self) -> None:
        self.assertTrue(KeyState().is_available())

    def test_plenty_of_quota_is_available(self) -> None:
        self.assertTrue(KeyState(remaining=500).is_available())

    def test_exhausted_month_is_unavailable_before_reset(self) -> None:
        self.assertFalse(KeyState(remaining=0, reset_at=time.time() + 3600).is_available())

    def test_exhausted_month_becomes_available_after_reset(self) -> None:
        self.assertTrue(KeyState(remaining=0, reset_at=time.time() - 10).is_available())


class HourlyQuotaTests(unittest.TestCase):
    """Pexels gioi han 200 request/gio, khong co header nao bao -> tu dem."""

    def test_key_under_hourly_limit_is_available(self) -> None:
        state = KeyState(remaining=20000, hourly_used=10, hour_started_at=time.time())
        self.assertTrue(state.is_available())

    def test_key_at_hourly_limit_is_unavailable(self) -> None:
        state = KeyState(
            remaining=20000,
            hourly_used=HOURLY_REQUEST_LIMIT,
            hour_started_at=time.time(),
        )
        self.assertFalse(state.is_available())

    def test_hourly_counter_resets_after_window(self) -> None:
        state = KeyState(
            remaining=20000,
            hourly_used=HOURLY_REQUEST_LIMIT,
            hour_started_at=time.time() - 3601,
        )
        self.assertTrue(state.is_available(), "qua 1 gio thi dem lai tu dau")

    def test_cooldown_blocks_key_temporarily(self) -> None:
        state = KeyState(remaining=20000, cooldown_until=time.time() + 60)
        self.assertFalse(state.is_available())
        self.assertTrue(KeyState(remaining=20000, cooldown_until=time.time() - 1).is_available())


class RateLimitClassificationTests(unittest.TestCase):
    """429 khong kem header -> phai suy ra la cham tran gio hay het han muc thang."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.state_path = Path(self.tmp.name) / "state.json"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_429_while_month_still_has_quota_is_treated_as_hourly(self) -> None:
        """Loi da tung mac: khoa key toi tan ky reset thang du chi cham tran gio."""
        pool = PexelsKeyPool.from_settings_value("k1", state_path=self.state_path)
        month_reset = time.time() + 29 * 24 * 3600
        pool.record_usage("k1", remaining=24000, limit=25000, reset_at=month_reset)

        pool.mark_rate_limited("k1")
        state = pool.states["k1"]

        self.assertGreater(state.remaining, 0, "khong duoc xoa han muc thang")
        self.assertLessEqual(
            state.cooldown_until - time.time(),
            HOURLY_COOLDOWN_SECONDS + 1,
            "chi nghi ngan, khong cho toi thang sau",
        )
        self.assertFalse(state.is_available())

    def test_429_with_month_nearly_empty_is_treated_as_monthly(self) -> None:
        pool = PexelsKeyPool.from_settings_value("k1", state_path=self.state_path)
        month_reset = time.time() + 3600
        pool.record_usage("k1", remaining=3, limit=25000, reset_at=month_reset)

        pool.mark_rate_limited("k1")
        state = pool.states["k1"]

        self.assertEqual(state.remaining, 0)
        self.assertEqual(state.cooldown_until, 0.0, "het thang thi doi reset, khong dung cooldown gio")

    def test_hourly_blocked_key_recovers_after_cooldown(self) -> None:
        pool = PexelsKeyPool.from_settings_value("k1", state_path=self.state_path)
        pool.record_usage("k1", remaining=24000, limit=25000, reset_at=time.time() + 29 * 24 * 3600)
        pool.mark_rate_limited("k1")

        self.assertEqual(pool.available_keys(), [])
        # Gia lap da qua thoi gian nghi va qua cua so 1 gio.
        state = pool.states["k1"]
        state.cooldown_until = time.time() - 1
        state.hour_started_at = time.time() - 3601
        self.assertEqual(pool.available_keys(), ["k1"])


class KeyPoolStateTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.state_path = Path(self.tmp.name) / "state.json"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_records_quota_and_persists_across_instances(self) -> None:
        pool = PexelsKeyPool.from_settings_value("k1\nk2", state_path=self.state_path)
        pool.record_usage("k1", remaining=10, limit=25000, reset_at=time.time() + 3600)

        reloaded = PexelsKeyPool.from_settings_value("k1\nk2", state_path=self.state_path)
        self.assertEqual(reloaded.states["k1"].remaining, 10)
        self.assertEqual(reloaded.states["k1"].limit, 25000)

    def test_hourly_counter_persists_across_instances(self) -> None:
        pool = PexelsKeyPool.from_settings_value("k1", state_path=self.state_path)
        for _ in range(7):
            pool.record_request("k1")
        pool.record_usage("k1", remaining=100, limit=25000, reset_at=time.time() + 3600)

        reloaded = PexelsKeyPool.from_settings_value("k1", state_path=self.state_path)
        self.assertEqual(reloaded.states["k1"].hourly_used, 7)

    def test_monthly_exhausted_key_is_skipped(self) -> None:
        pool = PexelsKeyPool.from_settings_value("k1\nk2", state_path=self.state_path)
        pool.record_usage("k1", remaining=0, limit=25000, reset_at=time.time() + 3600)
        self.assertEqual(pool.available_keys(), ["k2"])

    def test_all_keys_limited_gives_empty_list(self) -> None:
        pool = PexelsKeyPool.from_settings_value("k1\nk2", state_path=self.state_path)
        for key in ("k1", "k2"):
            pool.mark_rate_limited(key)
        self.assertEqual(pool.available_keys(), [])

    def test_state_file_does_not_store_raw_key(self) -> None:
        pool = PexelsKeyPool.from_settings_value("sieu_bi_mat_ABCDEF", state_path=self.state_path)
        pool.record_usage("sieu_bi_mat_ABCDEF", remaining=1, limit=2, reset_at=3)
        self.assertNotIn("sieu_bi_mat_ABCDEF", self.state_path.read_text(encoding="utf-8"))

    def test_corrupted_state_file_is_ignored(self) -> None:
        self.state_path.write_text("{ khong phai json", encoding="utf-8")
        pool = PexelsKeyPool.from_settings_value("k1", state_path=self.state_path)
        self.assertEqual(pool.available_keys(), ["k1"])

    def test_describe_shows_both_limits(self) -> None:
        pool = PexelsKeyPool.from_settings_value("k1", state_path=self.state_path)
        pool.record_request("k1")
        pool.record_usage("k1", remaining=24977, limit=25000, reset_at=time.time() + 3600)
        text = pool.describe("k1")
        self.assertIn("24977/25000", text)
        self.assertIn(f"{HOURLY_REQUEST_LIMIT - 1}/{HOURLY_REQUEST_LIMIT}", text)


class ClientKeyRotationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.pool = PexelsKeyPool.from_settings_value(
            "key_bi_chan\nkey_con_han", state_path=Path(self.tmp.name) / "state.json"
        )

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _fake_urlopen(self, limited_keys: set[str]):
        used: list[str] = []

        class FakeResponse:
            headers = {
                "X-Ratelimit-Limit": "25000",
                "X-Ratelimit-Remaining": "22370",
                "X-Ratelimit-Reset": str(int(time.time()) + 3600),
            }

            def read(self) -> bytes:
                return json.dumps({"photos": [], "next_page": None}).encode()

            def __enter__(self):
                return self

            def __exit__(self, *args) -> bool:
                return False

        def fake(request, timeout=None):
            key = request.get_header("Authorization")
            used.append(key)
            if key in limited_keys:
                # 429 that cua Pexels khong kem header ratelimit nao.
                raise HTTPError(request.full_url, 429, "Too Many Requests", {}, None)
            return FakeResponse()

        return fake, used

    def test_switches_to_next_key_when_first_is_limited(self) -> None:
        fake, used = self._fake_urlopen({"key_bi_chan"})
        with patch("providers.stock.pexels.client.urlopen", fake):
            payload = search_pexels_photos("castle", 5, 1, self.pool)

        self.assertEqual(used, ["key_bi_chan", "key_con_han"])
        self.assertEqual(payload["_pexels_key_index"], 1)
        self.assertEqual(self.pool.states["key_con_han"].remaining, 22370)

    def test_limited_key_not_retried_on_next_search(self) -> None:
        fake, used = self._fake_urlopen({"key_bi_chan"})
        with patch("providers.stock.pexels.client.urlopen", fake):
            search_pexels_photos("castle", 5, 1, self.pool)
            used.clear()
            search_pexels_photos("river", 5, 1, self.pool)

        self.assertEqual(used, ["key_con_han"], "key dang bi chan khong duoc goi lai")

    def test_counts_requests_for_hourly_quota(self) -> None:
        fake, _ = self._fake_urlopen(set())
        with patch("providers.stock.pexels.client.urlopen", fake):
            search_pexels_photos("castle", 5, 1, self.pool)
            search_pexels_photos("river", 5, 1, self.pool)

        self.assertEqual(self.pool.states["key_bi_chan"].hourly_used, 2)

    def test_raises_clear_error_when_every_key_limited(self) -> None:
        fake, _ = self._fake_urlopen({"key_bi_chan", "key_con_han"})
        with patch("providers.stock.pexels.client.urlopen", fake):
            with self.assertRaises(PexelsApiError) as ctx:
                search_pexels_photos("castle", 5, 1, self.pool)
        self.assertIn("bị giới hạn", str(ctx.exception))

    def test_missing_key_raises_clear_error(self) -> None:
        with self.assertRaises(PexelsApiError) as ctx:
            search_pexels_photos("castle", 5, 1, "")
        self.assertIn("Thiếu Pexels API key", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
