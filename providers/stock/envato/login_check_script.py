"""JavaScript kiểm tra trạng thái đăng nhập Envato."""

from __future__ import annotations


CHECK_LOGIN_SCRIPT = r"""
(() => {
  const clean = (value) => (value || "").replace(/\s+/g, " ").trim();
  const url = window.location.href;
  const text = clean(document.body?.innerText || "").toLowerCase();

  const loginSignals = [
    "log in",
    "login",
    "sign in",
    "email address",
    "password",
    "forgot password"
  ];

  const appSignals = [
    "[data-cy='nav-sidebar']",
    "[data-cy='item-card']",
    "button[data-cy='gen-ai-toggle']",
    "input[type='search']"
  ];

  const hasAppSignal = appSignals.some((selector) => Boolean(document.querySelector(selector)));
  const hasLoginText = loginSignals.some((signal) => text.includes(signal));
  const looksAuthUrl = /login|sign[_-]?in|account\.envato\.com|auth/i.test(url);
  const hasUserNav = text.includes("generation history");

  const loggedIn = Boolean(hasAppSignal || hasUserNav) && !looksAuthUrl;
  const notLoggedIn = Boolean(looksAuthUrl || hasLoginText) && !hasAppSignal;

  return JSON.stringify({
    logged_in: loggedIn,
    not_logged_in: notLoggedIn,
    url,
    debug: {
      has_app_signal: hasAppSignal,
      has_login_text: hasLoginText,
      looks_auth_url: looksAuthUrl,
      has_user_nav: hasUserNav,
      ready_state: document.readyState
    }
  });
})();
"""
