"""Tự đăng nhập Muse bằng email + mã OTP đọc từ link của nơi bán tài khoản (khi cookie phiên hết hạn).

Quy trình (khảo sát trang thật 2026-12-17, đăng nhập qua tài khoản Meta):
  muse.ai (chưa đăng nhập) có form: input[autocomplete~=username] "Mobile number or email" + nút submit "Continue"
  → màn "Enter your code to log in": một input[autocomplete=one-time-code] (6 số), ô "Remember this device"
    (mặc định tick), nút submit "Next" bị tắt tới khi đủ 6 số
  → vào lại muse.ai đã đăng nhập (ô chat sẵn sàng).
Link OTP (vd. https://otp.haiproxy.top/read?email=..&key=..) là trang JS gọi `/otp?email=..&key=..` → JSON
`{otp, receivedAt, subject, ...}`; mã mới = mã có receivedAt khác mã đọc được trước khi bấm Continue.
Link tempmail.plus (vd. https://tempmail.plus/en/?ten@mailto.plus) là giao diện web, không trả mã khi tải thẳng:
với link này tool gọi API thật của tempmail.plus (`/api/mails` lấy mail mới nhất → `/api/mails/<id>` đọc nội dung
→ tìm chuỗi 6 số), dùng `timestamp` của mail làm dấu thời gian để phân biệt mã mới với mã cũ.
Selector dựa vào thuộc tính autocomplete/type nên chạy được cả giao diện tiếng Việt.

Chạy trên trang điều khiển (`MuseClient.page`) của tài khoản đang dùng, nên cookie mới nằm luôn trong profile đó.
"""

from __future__ import annotations

import json
import re
import time
from typing import Any, Callable
from urllib.parse import urlsplit, urlunsplit

from PySide6.QtCore import QObject, Qt, QTimer, QUrl
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkReply, QNetworkRequest

from providers.muse import dom_scripts
from providers.muse.muse_client import MuseClient

LOGIN_TIMEOUT_SEC = 180
TICK_MS = 1500
# Chờ email OTP về tối đa chừng này sau khi bấm Continue; quá thì bấm "Resend code" một lần.
OTP_WAIT_SEC = 60
# Đã nhập mã mà vẫn ở màn nhập mã quá chừng này: mã sai/hết hạn.
CODE_ACCEPT_SEC = 25
EMAIL_ATTEMPTS = 2
# Mỗi màn chọn cách đăng nhập / tài khoản đã nhớ bấm tối đa chừng này lần.
MAX_CLICKS = 3

LoginCallback = Callable[[bool, str], None]

# Ba kiểu màn đăng nhập Muse (ghi nhận 17/12/2026):
#   A. ô email "Số di động hoặc email" + nút Tiếp tục (màn chính, xử lý ở bước "email");
#   B. "Chào mừng bạn đến với Muse": Tiếp tục bằng Facebook / Instagram / "Dùng email hoặc số di động" (bấm nút cuối → A);
#   C. "Đăng nhập vào Muse": thẻ tài khoản đã nhớ (tên + email) với nút "Đăng nhập" / "Dùng tài khoản khác"
#      (gặp sau khi nhập mã OTP xong + "Nhớ thiết bị này"): đúng email thì bấm Đăng nhập, khác thì Dùng tài khoản khác.
_PROBE_BODY = r"""
const visible = (el) => Boolean(el && el.offsetParent && el.getBoundingClientRect().width > 0);
const inputs = [...document.querySelectorAll("input")].filter(visible);
const code = inputs.find((i) => /one-time-code/i.test(i.autocomplete || "") ||
  /security code|mã bảo mật|mã xác|verification code|confirmation code/i.test(i.getAttribute("aria-label") || ""));
const user = inputs.find((i) => !i.closest("[data-hatch-composer-input-row], nav") &&
  (/username|email/i.test(i.autocomplete || "") || i.type === "email" ||
   /email|di động|mobile/i.test((i.getAttribute("aria-label") || "") + " " + (i.placeholder || ""))));
const box = composer();
const composerReady = Boolean(box && box.getBoundingClientRect().width > 0 && Object.keys(box).some((k) => k.startsWith("__reactProps")));
const clickables = [...document.querySelectorAll("button, a, [role=button]")].filter(visible);
const label = (b) => clean(b.innerText || b.getAttribute("aria-label") || "").toLowerCase();
// B: nút "Dùng email hoặc số di động" (tiếng Anh: "Use email or mobile number", "Continue with email").
const useEmail = clickables.find((b) => /^(dùng|sử dụng|use|continue with|tiếp tục (bằng|với))\s.*(email|e-mail)/.test(label(b)));
// C: thẻ tài khoản đã nhớ. Tìm phần tử chứa đúng email rồi đi lên tới khối có nút "Đăng nhập"/"Log in"/"Continue".
const loginWord = /^(đăng nhập|log in|login|sign in|continue|tiếp tục)$/;
const otherWord = /^(dùng tài khoản khác|use (another|a different) account|switch account|đổi tài khoản)$/;
let savedBtn = null, savedEmail = "";
const emailNode = [...document.querySelectorAll("div, span, p")].find((e) => visible(e) && e.children.length === 0 && /@/.test(e.textContent || "") && /^\S+@\S+\.\S+$/.test(clean(e.textContent)));
if (emailNode) {
  savedEmail = clean(emailNode.textContent).toLowerCase();
  for (let n = emailNode.parentElement; n && n !== document.body && !savedBtn; n = n.parentElement) {
    savedBtn = [...n.querySelectorAll("button, [role=button]")].filter(visible).find((b) => loginWord.test(label(b))) || null;
  }
}
const otherBtn = clickables.find((b) => otherWord.test(label(b)));
const submit = [...document.querySelectorAll('button[type="submit"]')].find(visible);
const alertText = [...document.querySelectorAll('[role="alert"], [aria-live="assertive"]')].map((e) => clean(e.textContent)).filter(Boolean).join(" | ");
let stage = "unknown";
// Trạm kiểm tra bảo mật của Meta (auth.meta.com/checkpoints, facebook.com/checkpoint): phải xác minh tay.
if (/\/checkpoints?\//i.test(location.pathname)) stage = "checkpoint";
else if (code) stage = "code";
else if (user) stage = "email";
else if (composerReady) stage = "logged_in";
else if (savedBtn || otherBtn) stage = "saved";
else if (useEmail) stage = "choose";
const act = window.__ytsLoginAct;
if (act && act.stage === stage) {
  window.__ytsLoginAct = null;
  if (stage === "choose" && useEmail) { useEmail.click(); return reply(true, "clicked", "use_email"); }
  if (stage === "saved") {
    if (savedBtn && savedEmail === act.email) { savedBtn.click(); return reply(true, "clicked", "saved_login"); }
    if (otherBtn) { otherBtn.click(); return reply(true, "clicked", "other_account"); }
  }
  return reply(false, "no_click", "Không thấy nút để bấm ở bước " + stage);
}
return reply(true, stage, "", {
  url: location.href,
  loading: document.readyState !== "complete",
  submit_enabled: Boolean(submit && !submit.disabled && submit.getAttribute("aria-disabled") !== "true"),
  value: (code || user || {}).value || "",
  saved_email: savedEmail,
  alert: alertText.slice(0, 300),
  text: clean(document.body ? document.body.innerText : "").slice(0, 400),
});
"""
_PROBE_JS = dom_scripts._wrap(_PROBE_BODY)


def _click_js(stage: str, email: str) -> str:
    """Bấm nút của màn B ("Dùng email...") hoặc C (thẻ tài khoản đã nhớ) nếu trang vẫn đang ở đúng màn đó."""
    return dom_scripts._wrap(
        "window.__ytsLoginAct = " + json.dumps({"stage": stage, "email": email.lower()}) + ";\n" + _PROBE_BODY
    )


def _fill_js(kind: str, value: str, submit: bool) -> str:
    """Điền ô email/mã (setter gốc + sự kiện input cho React) rồi bấm nút submit của form nếu `submit`."""
    return dom_scripts._wrap(r"""
const kind = %s, value = %s, doSubmit = %s;
const visible = (el) => Boolean(el && el.offsetParent && el.getBoundingClientRect().width > 0);
const inputs = [...document.querySelectorAll("input")].filter(visible);
const el = kind === "code"
  ? inputs.find((i) => /one-time-code/i.test(i.autocomplete || "") || /security code|mã bảo mật|mã xác|verification code|confirmation code/i.test(i.getAttribute("aria-label") || ""))
  : inputs.find((i) => !i.closest("[data-hatch-composer-input-row], nav") && (/username|email/i.test(i.autocomplete || "") || i.type === "email" || /email|di động|mobile/i.test((i.getAttribute("aria-label") || "") + " " + (i.placeholder || ""))));
if (!el) return reply(false, "no_input", "Không thấy ô " + kind);
if (value !== null) {
  el.focus();
  Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value").set.call(el, value);
  el.dispatchEvent(new Event("input", { bubbles: true }));
  el.dispatchEvent(new Event("change", { bubbles: true }));
}
if (!doSubmit) return reply(true, "filled", "", { value: el.value });
const form = el.closest("form");
const btn = (form && form.querySelector('button[type="submit"]')) || [...document.querySelectorAll('button[type="submit"]')].find(visible);
if (!btn || btn.disabled || btn.getAttribute("aria-disabled") === "true") return reply(false, "submit_disabled", "Nút tiếp tục đang tắt", { value: el.value });
btn.click();
return reply(true, "submitted", "", { value: el.value });
""" % (json.dumps(kind), json.dumps(value), "true" if submit else "false"))


_RESEND_JS = dom_scripts._wrap(r"""
const btn = [...document.querySelectorAll("button, [role=button]")].find((b) => /^(resend code|gửi lại mã)$/i.test(clean(b.textContent)));
if (!btn) return reply(false, "no_button", "Không thấy nút gửi lại mã");
btn.click();
return reply(true, "resent", "");
""")


def otp_api_url(otp_url: str) -> str:
    """Link trang đọc OTP (/read?...) → API JSON (/otp?...); link khác thì dùng nguyên."""
    parts = urlsplit(otp_url.strip())
    if parts.path.rstrip("/").endswith("/read"):
        path = parts.path.rstrip("/")[: -len("/read")] + "/otp"
        return urlunsplit((parts.scheme, parts.netloc, path, parts.query, ""))
    return otp_url.strip()


def parse_otp_payload(raw: bytes) -> tuple[str, str]:
    """(mã, dấu thời gian nhận) từ JSON `{otp, receivedAt}`; không phải JSON thì tìm chuỗi 6 số trong nội dung."""
    text = raw.decode("utf-8", "replace")
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        data = None
    if isinstance(data, dict):
        code = str(data.get("otp") or data.get("code") or "").strip()
        stamp = str(data.get("receivedAt") or data.get("received_at") or data.get("date") or "")
        return (re.sub(r"\D", "", code) if code else ""), stamp
    match = re.search(r"(?<!\d)(\d{6})(?!\d)", re.sub(r"<[^>]+>", " ", text))
    return (match.group(1) if match else ""), ""


def is_tempmail_url(otp_url: str) -> bool:
    """Link OTP có phải giao diện web tempmail.plus không (phải đọc qua API, không tải thẳng được)."""
    return "tempmail.plus" in urlsplit(otp_url.strip()).netloc.lower()


def tempmail_email(otp_url: str, fallback: str) -> str:
    """Email hộp thư tempmail.plus: lấy từ sau dấu `?` của link; không có thì dùng email đăng nhập."""
    query = urlsplit(otp_url.strip()).query.strip()
    # Link kiểu https://tempmail.plus/en/?ten@mailto.plus → email nằm nguyên trong query (không "key=value").
    if query and "@" in query and "=" not in query.split("@", 1)[0]:
        return query
    return fallback


def code_from_mail(data: dict[str, Any]) -> str:
    """Tìm mã 6 số trong một mail đọc từ tempmail.plus (gộp subject + text + html, bỏ thẻ HTML)."""
    blob = " ".join(str(data.get(k) or "") for k in ("subject", "text", "html"))
    match = re.search(r"(?<!\d)(\d{6})(?!\d)", re.sub(r"<[^>]+>", " ", blob))
    return match.group(1) if match else ""


class MuseOtpLogin(QObject):
    """Một lần đăng nhập; callback(ok, lỗi) đúng một lần. Gọi `start()`; `cancel()` để dừng."""

    def __init__(self, client: MuseClient, email: str, otp_url: str, callback: LoginCallback, log: Callable[[str], None]) -> None:
        super().__init__(client)
        self.client = client
        self.email = email
        # Hai nguồn OTP: "tempmail" (đọc hộp thư tempmail.plus qua API) hoặc "generic" (tải thẳng link → JSON/6 số).
        if is_tempmail_url(otp_url):
            self.otp_source = "tempmail"
            parts = urlsplit(otp_url.strip())
            self.mail_api_base = f"{parts.scheme or 'https'}://{parts.netloc}/api"
            self.mail_email = tempmail_email(otp_url, email)
            self.api_url = ""
        else:
            self.otp_source = "generic"
            self.mail_api_base = ""
            self.mail_email = ""
            self.api_url = otp_api_url(otp_url)
        self.callback = callback
        self.log = log
        self.net = QNetworkAccessManager(self)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self._tick)
        self.deadline = 0.0
        self.done = False
        self.cancelled = False
        # Dừng vì Meta bắt xác minh tài khoản (checkpoint), không phải lỗi tạm thời.
        self.checkpoint = False
        self.page_loaded = False
        self.old_otp: tuple[str, str] | None = None  # (mã, receivedAt) trước khi bấm Continue
        self.email_sent_at = 0.0
        self.email_attempts = 0
        self.resent = False
        self.code_sent_at = 0.0
        self.code = ""
        self.code_stamp = ""
        self.clicks: dict[str, int] = {}
        self.fetching = False
        self.last_stage = ""

    # ---------- vòng chạy ----------

    def start(self) -> None:
        self.deadline = time.time() + LOGIN_TIMEOUT_SEC
        self.log(f"bắt đầu tự đăng nhập {self.email}")
        self.client._keep_visible()
        self.client._ready_timer.stop()
        # Đọc mã cũ trước để phân biệt với mã mới gửi về.
        self._fetch_otp(self._on_old_otp)

    def cancel(self) -> None:
        self.cancelled = True
        self._finish(False, "Đã hủy tự đăng nhập")

    def _on_old_otp(self, code: str, stamp: str, error: str) -> None:
        self.old_otp = (code, stamp) if not error else ("", "")
        if error:
            self.log(f"chưa đọc được link OTP trước khi đăng nhập: {error}")
        # Chỉ dò sau khi muse.ai tải xong: dò sớm sẽ đọc trang cũ (vd. đoạn chat còn đăng nhập trước khi xóa phiên)
        # và tưởng đã đăng nhập (lỗi gặp 2026-12-17).
        page = self.client.page

        def loaded(_ok: bool) -> None:
            try:
                page.loadFinished.disconnect(loaded)
            except (RuntimeError, TypeError):
                pass
            self.page_loaded = True
            self._next(TICK_MS)

        page.loadFinished.connect(loaded)
        page.load(QUrl(MuseClient.HOME_URL))
        self._next(TICK_MS * 2)  # chưa tải xong thì _tick chờ tiếp; quá hạn thì báo lỗi

    def _tick(self) -> None:
        if self.done:
            return
        if time.time() > self.deadline:
            self._finish(False, f"Quá {LOGIN_TIMEOUT_SEC}s chưa đăng nhập xong (bước {self.last_stage or '?'})")
            return
        if not self.page_loaded or self.client.page.isLoading():
            self._next()
            return
        self.client.run(_PROBE_JS, self._on_probe)

    def _next(self, ms: int = TICK_MS) -> None:
        if not self.done:
            self.timer.start(ms)

    def _on_probe(self, result: dict[str, Any] | None, error: str) -> None:
        if self.done:
            return
        stage = (result or {}).get("code") or "unknown"
        data = (result or {}).get("data") or {}
        entered = stage != self.last_stage
        if entered:
            extra = f" email đã nhớ={data.get('saved_email')}" if data.get("saved_email") else ""
            self.log(f"tự đăng nhập: bước {stage} url={data.get('url')}{extra} {('lỗi trang: ' + data['alert']) if data.get('alert') else ''}")
            self.last_stage = stage
        if error or data.get("loading"):
            self._next()
            return
        now = time.time()
        if stage == "logged_in":
            self._finish(True, "")
        elif stage == "checkpoint":
            self.checkpoint = True
            self._finish(False, "Meta yêu cầu xác minh tài khoản (checkpoint: xác nhận là người thật) — cần đăng nhập tay một lần")
        elif stage == "email":
            self._on_email_stage(now, data)
        elif stage == "code":
            if entered and self.code_sent_at:
                # Muse hỏi mã lần nữa (vd. sau màn tài khoản đã nhớ): chờ mã mới, không dùng lại mã cũ.
                self.log("Muse hỏi mã lần nữa, chờ mã OTP mới")
                self.old_otp = (self.code, self.code_stamp)
                self.code = ""
                self.code_sent_at = 0.0
                self.email_sent_at = now
            self._on_code_stage(now, data)
        elif stage in ("choose", "saved"):
            self._click(stage)
        else:
            self._next()

    def _click(self, stage: str) -> None:
        """Màn B/C: bấm nút (tối đa MAX_CLICKS lần mỗi màn, tránh lặp vô hạn)."""
        count = self.clicks.get(stage, 0)
        if count >= MAX_CLICKS:
            self._finish(False, f"Bấm qua màn đăng nhập '{stage}' {count} lần vẫn không vào được Muse")
            return
        self.clicks[stage] = count + 1

        def done(result: dict[str, Any] | None, error: str) -> None:
            self.log(f"bấm ở bước {stage}: {(result or {}).get('message') or error or (result or {}).get('code')}")
            self._next(TICK_MS * 2)

        self.client.run(_click_js(stage, self.email), done)

    def _on_email_stage(self, now: float, data: dict[str, Any]) -> None:
        if self.code_sent_at:
            # Đã nhập mã mà bị đưa về màn email: mã không được chấp nhận.
            self._finish(False, f"Muse quay về màn nhập email sau khi nhập mã. {data.get('alert') or ''}".strip())
            return
        if self.email_sent_at and now - self.email_sent_at < 12:
            self._next()
            return
        if self.email_attempts >= EMAIL_ATTEMPTS:
            self._finish(False, f"Bấm Tiếp tục với email nhưng Muse không sang màn nhập mã. {data.get('alert') or ''}".strip())
            return
        self.email_attempts += 1
        self.email_sent_at = now
        if self.email_attempts > 1:
            self._type("email")
        else:
            self._fill_then_submit("email", self.email)

    def _on_code_stage(self, now: float, data: dict[str, Any]) -> None:
        if not self.email_sent_at:
            self.email_sent_at = now  # Đã ở màn nhập mã sẵn (lần trước bấm Continue rồi).
        if self.code_sent_at:
            if now - self.code_sent_at > CODE_ACCEPT_SEC:
                self._finish(False, f"Muse không nhận mã OTP {self.code}. {data.get('alert') or ''}".strip())
            else:
                self._next()
            return
        if self.code:
            self.code_sent_at = now
            self._fill_then_submit("code", self.code)
            return
        if now - self.email_sent_at > OTP_WAIT_SEC and not self.resent:
            self.resent = True
            self.email_sent_at = now
            self.log("chưa thấy mã OTP mới, bấm gửi lại mã")
            self.client.run(_RESEND_JS, lambda r, e: self._next())
            return
        if now - self.email_sent_at > OTP_WAIT_SEC * 2:
            self._finish(False, "Không nhận được mã OTP mới từ link OTP")
            return
        if not self.fetching:
            self._fetch_otp(self._on_new_otp)
        self._next(3000)

    def _on_new_otp(self, code: str, stamp: str, error: str) -> None:
        if error:
            self.log(f"đọc link OTP lỗi: {error}")
            return
        if not code or len(code) < 4 or (code, stamp) == self.old_otp:
            return
        if self.old_otp and stamp and stamp == self.old_otp[1]:
            return
        self.code = code
        self.code_stamp = stamp
        self.log(f"đã có mã OTP mới (nhận lúc {stamp or '?'})")

    def _fill_then_submit(self, kind: str, value: str) -> None:
        """Điền ô, chờ một nhịp cho React bật nút Tiếp rồi mới bấm (bấm ngay có lúc nút còn tắt — 17/12/2026)."""
        def filled(result: dict[str, Any] | None, error: str) -> None:
            if (result or {}).get("code") != "filled":
                self.log(f"điền {kind} lỗi: {error or (result or {}).get('message')}")
                self._next()
                return
            QTimer.singleShot(700, lambda: self.client.run(_fill_js(kind, None, True), self._after_fill(kind)))

        self.client.run(_fill_js(kind, value, False), filled)

    def _after_fill(self, kind: str) -> Callable[[dict[str, Any] | None, str], None]:
        def done(result: dict[str, Any] | None, error: str) -> None:
            code = (result or {}).get("code")
            if code != "submitted":
                # Setter JS không làm React nhận chữ (nút tiếp tục vẫn tắt): gõ phím thật.
                self.log(f"điền {kind} bằng script chưa bấm được ({error or code}), gõ phím thật")
                self._type(kind)
                return
            self._next(TICK_MS * 2)
        return done

    def _type(self, kind: str) -> None:
        value = self.code if kind == "code" else self.email

        def typed(result: dict[str, Any] | None, error: str) -> None:
            for ch in value:
                self.client._press_key(Qt.Key(ord(ch.upper())), Qt.KeyboardModifier.NoModifier, ch)
            QTimer.singleShot(600, lambda: self.client.run(_fill_js(kind, None, True), lambda r, e: self._next(TICK_MS * 2)))

        # Xoá ô (và focus vào ô) rồi gõ từng ký tự như người dùng.
        self.client.run(_fill_js(kind, "", False), typed)

    # ---------- đọc OTP ----------

    def _http_get(self, url_str: str) -> QNetworkReply:
        """GET một URL (thêm tham số chống cache + User-Agent trình duyệt để tempmail.plus không chặn)."""
        url = QUrl(url_str)
        query = url.query()
        url.setQuery((query + "&" if query else "") + f"_={int(time.time() * 1000)}")
        request = QNetworkRequest(url)
        request.setTransferTimeout(15000)
        request.setRawHeader(b"Cache-Control", b"no-store")
        request.setRawHeader(b"User-Agent", b"Mozilla/5.0")
        request.setRawHeader(b"Accept", b"application/json, text/plain, */*")
        return self.net.get(request)

    def _fetch_otp(self, done: Callable[[str, str, str], None]) -> None:
        self.fetching = True
        if self.otp_source == "tempmail":
            self._fetch_tempmail_otp(done)
        else:
            self._fetch_generic_otp(done)

    def _fetch_generic_otp(self, done: Callable[[str, str, str], None]) -> None:
        """Tải thẳng link OTP → JSON `{otp, receivedAt}` hoặc text có chuỗi 6 số."""
        reply = self._http_get(self.api_url)

        def finished() -> None:
            self.fetching = False
            reply.deleteLater()
            if reply.error() != QNetworkReply.NetworkError.NoError:
                done("", "", reply.errorString())
                return
            code, stamp = parse_otp_payload(bytes(reply.readAll()))
            done(code, stamp, "")

        reply.finished.connect(finished)

    # Số mail mới nhất tối đa mở ra để tìm mã (mail chứa mã luôn là mail mới nhất → 1-2 là đủ).
    TEMPMAIL_SCAN = 3

    def _fetch_tempmail_otp(self, done: Callable[[str, str, str], None]) -> None:
        """Đọc hộp thư tempmail.plus: lấy danh sách mail → mở lần lượt mail mới nhất tìm mã 6 số."""
        list_url = f"{self.mail_api_base}/mails?email={self.mail_email}&limit=20&epin="
        reply = self._http_get(list_url)

        def listed() -> None:
            reply.deleteLater()
            if reply.error() != QNetworkReply.NetworkError.NoError:
                self.fetching = False
                done("", "", reply.errorString())
                return
            try:
                data = json.loads(bytes(reply.readAll()).decode("utf-8", "replace"))
            except json.JSONDecodeError as exc:
                self.fetching = False
                done("", "", f"danh sách mail không phải JSON: {exc}")
                return
            mails = [m for m in (data.get("mail_list") or []) if isinstance(m, dict)][: self.TEMPMAIL_SCAN]
            self._scan_mails(mails, done)

        reply.finished.connect(listed)

    def _scan_mails(self, mails: list[dict[str, Any]], done: Callable[[str, str, str], None]) -> None:
        """Mở từng mail (mới nhất trước), trả về mã 6 số đầu tiên tìm thấy kèm timestamp của mail đó."""
        if not mails:
            self.fetching = False
            done("", "", "")  # chưa có mail nào chứa mã: coi như chưa có mã mới, chờ tiếp
            return
        mail, rest = mails[0], mails[1:]
        mail_id = mail.get("mail_id")
        stamp = str(mail.get("timestamp") or mail.get("time") or "")
        reply = self._http_get(f"{self.mail_api_base}/mails/{mail_id}?email={self.mail_email}&epin=")

        def detailed() -> None:
            reply.deleteLater()
            if reply.error() != QNetworkReply.NetworkError.NoError:
                self._scan_mails(rest, done)  # mail này lỗi thì thử mail kế
                return
            try:
                detail = json.loads(bytes(reply.readAll()).decode("utf-8", "replace"))
            except json.JSONDecodeError:
                self._scan_mails(rest, done)
                return
            code = code_from_mail(detail) if isinstance(detail, dict) else ""
            if code:
                self.fetching = False
                done(code, stamp, "")
                return
            self._scan_mails(rest, done)

        reply.finished.connect(detailed)

    def _finish(self, ok: bool, error: str) -> None:
        if self.done:
            return
        self.done = True
        self.timer.stop()
        self.log("tự đăng nhập xong" if ok else f"tự đăng nhập lỗi: {error}")
        self.callback(ok, error)
        self.deleteLater()
