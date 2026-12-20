from __future__ import annotations

from infrastructure.browser.cookie_import import CookieSpec, parse_cookies, serialize_cookies_json


def test_exported_json_round_trips_cookie_security_attributes():
    source = [
        CookieSpec(
            name="envatosession",
            value="secret-value",
            domain="account.envato.com",
            path="/",
            secure=True,
            http_only=True,
            host_only=True,
            same_site="no_restriction",
            expires=1_900_000_000.0,
        ),
        CookieSpec(
            name="envatoid",
            value="another-secret",
            domain=".envato.com",
            secure=True,
            host_only=False,
            same_site="lax",
            expires=None,
        ),
    ]

    exported = serialize_cookies_json(source)
    restored = parse_cookies(exported, ".envato.com")

    assert restored == source
    assert exported.endswith("\n")
