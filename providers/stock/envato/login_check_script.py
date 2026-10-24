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
  // Trang chủ khi chưa đăng nhập vẫn có sidebar/ô search nhưng có nút "Sign in" (thường ở cuối sidebar).
  const hasSignInButton = Array.from(document.querySelectorAll("a, button")).some((el) =>
    /^(sign in|log in|login)$/i.test(clean(el.innerText || el.textContent))
  );

  const loggedIn = Boolean(hasAppSignal || hasUserNav) && !looksAuthUrl && !hasSignInButton;
  const notLoggedIn = hasSignInButton || (Boolean(looksAuthUrl || hasLoginText) && !hasAppSignal);

  return JSON.stringify({
    logged_in: loggedIn,
    not_logged_in: notLoggedIn,
    url,
    debug: {
      has_app_signal: hasAppSignal,
      has_login_text: hasLoginText,
      looks_auth_url: looksAuthUrl,
      has_user_nav: hasUserNav,
      has_sign_in_button: hasSignInButton,
      ready_state: document.readyState
    }
  });
})();
"""
