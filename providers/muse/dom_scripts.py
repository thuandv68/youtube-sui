"""JavaScript điều khiển trang chat muse.ai qua DOM.

Selector lấy từ khảo sát trang thật (2026-09-30), không dùng class Tailwind sinh động:
- ô nhập: textarea trong [data-hatch-composer-input-row] (aria-label "Nhắn tin")
- nút gửi: button[data-pel-click="chat_send_message"] (aria-label "Gửi", chỉ hiện khi có chữ)
- tin chat: [data-message-item="true"] với data-message-role = user | assistant
- video kết quả: [data-hatch-video-wrapper] > video, src là blob: mp4 (1280×720),
  aria-label chứa tên file "media-generation-<tên>-<uuid>.mp4"
Nút "Tải video xuống" chỉ hiện khi hover nên không dùng; đọc thẳng blob của thẻ video.

Mọi script trả JSON string { ok, code, message, data } (runJavaScript không chờ Promise:
việc async như đọc blob ghi kết quả vào window.__ytsMuse rồi Python đọc dần).
"""

from __future__ import annotations

import json

_COMMON = r"""
const clean = (v) => String(v || "").replace(/\s+/g, " ").trim();
const norm = (v) => String(v || "").normalize("NFC").toLowerCase().replace(/[^\p{L}\p{N}]/gu, "");
const composer = () =>
  document.querySelector("[data-hatch-composer-input-row] textarea") ||
  document.querySelector("textarea[data-hatch-composer-prehydration-input]");
const sendButton = () => document.querySelector('button[data-pel-click="chat_send_message"]');
const messages = () => [...document.querySelectorAll('[data-message-item="true"]')];
const bodyText = (m) => {
  const s = m.querySelector("[data-message-accessibility-surrogate]");
  return clean((s || m).textContent);
};
const userMatches = (key) => messages().filter((m) => m.dataset.messageRole === "user" && norm(bodyText(m)).includes(key));
// Các tin sau tin người dùng `anchor` cho tới tin người dùng kế tiếp (lượt trả lời của Muse).
const replyOf = (anchor) => {
  const all = messages();
  const out = [];
  for (let i = all.indexOf(anchor) + 1; i < all.length; i++) {
    if (all[i].dataset.messageRole === "user") break;
    out.push(all[i]);
  }
  return out;
};
const reply = (ok, code, message, data) => JSON.stringify({ ok, code, message, data: data ?? null });
const store = () => (window.__ytsMuse = window.__ytsMuse || {});
"""


def _wrap(body: str) -> str:
    return "(() => {\n" + _COMMON + "\ntry {\n" + body + "\n} catch (e) { return reply(false, 'exception', String(e && e.stack || e)); }\n})()"


STATE_JS = _wrap(r"""
const host = location.hostname;
const onMuse = /(^|\.)muse\.ai$/i.test(host);
const text = clean(document.body ? document.body.innerText : "").toLowerCase().slice(0, 4000);
// Trang chưa đăng nhập vẫn có textarea "Nhắn tin" render sẵn (ẩn, rộng 0, chưa hydrate):
// chỉ tin ô nhập đang hiển thị và đã được React gắn (có __reactProps).
const box = composer();
const composerReady = Boolean(
  box && box.getBoundingClientRect().width > 0 && Object.keys(box).some((k) => k.startsWith("__reactProps"))
);
// Form đăng nhập Muse (Meta): ô "Số di động hoặc email" → mã xác minh.
// Không tính ô "Tìm kiếm" của panel đoạn chat phụ (cũng là input text).
const loginInput = [...document.querySelectorAll("input")].some((i) => {
  if (!i.offsetParent || i.closest("[data-hatch-composer-input-row], nav, [data-testid='hatch-chat-search-field']")) return false;
  const hint = [i.type, i.name, i.autocomplete, i.placeholder, i.getAttribute("aria-label")].join(" ").toLowerCase();
  return /email|tel|phone|di động|điện thoại|one-time-code|mã|code|username/.test(hint);
});
const loginSignals = ["đăng nhập hoặc tạo tài khoản", "số di động hoặc email", "log in or create", "mobile number or email", "mã xác minh", "verification code", "confirmation code"];
const loginText = loginSignals.some((s) => text.includes(s));
const loginUrl = /login|signin|sign-in|auth|onboard/i.test(location.pathname);
const loginForm = loginInput || loginText || loginUrl;
return reply(true, "state", "", {
  url: location.href,
  ready_state: document.readyState,
  visibility: document.visibilityState,
  on_muse: onMuse,
  composer_ready: composerReady,
  logged_in: onMuse && composerReady && !loginForm,
  not_logged_in: loginForm && !composerReady,
  messages: messages().length,
});
""")


def fill_js(message: str) -> str:
    """Gõ tin vào ô nhập (setter gốc + sự kiện input để React nhận giá trị)."""
    return _wrap(f"const message = {json.dumps(message)};\n" + r"""
const box = composer();
if (!box) return reply(false, "no_composer", "Không thấy ô nhập tin của Muse");
box.focus();
const setter = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, "value").set;
setter.call(box, message);
box.dispatchEvent(new Event("input", { bubbles: true }));
return reply(true, "filled", "", { length: box.value.length });
""")


def attach_js(files: list[dict]) -> str:
    """Đính kèm ảnh vào ô nhập: dựng File từ base64, gán vào input[type=file] ẩn cạnh ô nhập rồi phát `change`.

    `files`: [{name, mime, b64}]. Khảo sát trang thật 2026-11-20: trong [data-hatch-composer-chrome] có
    <input type="file" multiple class="sr-only"> (nút "Đính kèm file" chỉ bấm vào input này).
    """
    return _wrap(f"const files = {json.dumps(files)};\n" + r"""
const chrome = document.querySelector("[data-hatch-composer-chrome]") || document;
const input = chrome.querySelector('input[type="file"]') || document.querySelector('input[type="file"]');
if (!input) return reply(false, "no_file_input", "Không thấy ô chọn file của Muse");
const dt = new DataTransfer();
for (const f of files) {
  const bin = atob(f.b64);
  const u8 = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) u8[i] = bin.charCodeAt(i);
  dt.items.add(new File([u8], f.name, { type: f.mime }));
}
input.files = dt.files;
input.dispatchEvent(new Event("input", { bubbles: true }));
input.dispatchEvent(new Event("change", { bubbles: true }));
return reply(true, "attached", "", { count: dt.files.length });
""")


ATTACH_STATE_JS = _wrap(r"""
// Ảnh đã đính kèm hiện thành ô xem trước trong khung ô nhập; đang tải lên thì có thanh tiến trình / aria-busy.
const chrome = document.querySelector("[data-hatch-composer-chrome]");
if (!chrome) return reply(false, "no_composer", "Không thấy khung ô nhập của Muse");
const imgs = [...chrome.querySelectorAll("img")].filter((i) => i.getBoundingClientRect().width > 0).length;
const busy = chrome.querySelectorAll('[role="progressbar"], [aria-busy="true"]').length;
return reply(true, "attach_state", "", { images: imgs, busy, html: chrome.outerHTML.slice(0, 3000) });
""")


def submit_js(message: str) -> str:
    """Bấm Gửi khi ô nhập đúng là tin cần gửi (tránh gửi nhầm nội dung khác)."""
    return _wrap(f"const message = {json.dumps(message)};\n" + r"""
const box = composer();
if (!box) return reply(false, "no_composer", "Không thấy ô nhập tin của Muse");
if (box.value !== message) return reply(false, "value_changed", "Nội dung ô nhập đã bị thay đổi, không gửi");
const button = sendButton();
if (!button) return reply(false, "no_send_button", "Không thấy nút Gửi của Muse");
if (button.disabled) return reply(false, "send_disabled", "Nút Gửi đang bị khóa (Muse có thể đang bận)");
button.click();
return reply(true, "submitted", "");
""")


def attach_files_js(files: list[dict[str, str]]) -> str:
    """Nạp ảnh thẳng vào input file của Muse, không mở hộp chọn file của hệ điều hành."""
    return _wrap(f"const incoming = {json.dumps(files)};\n" + r"""
const allInputs = [...document.querySelectorAll('input[type="file"]')];
const input = allInputs.find((el) => {
  const accept = clean(el.accept).toLowerCase();
  return !accept || accept.includes("image") || accept.includes("png") || accept.includes("jpeg") || accept.includes("webp");
});
if (!input) return reply(false, "no_file_input", "Không thấy ô nhận file ảnh của Muse");
const transfer = new DataTransfer();
for (const item of incoming) {
  const binary = atob(item.data);
  const bytes = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i++) bytes[i] = binary.charCodeAt(i);
  transfer.items.add(new File([bytes], item.name, { type: item.mime, lastModified: Date.now() }));
}
input.files = transfer.files;
input.dispatchEvent(new Event("input", { bubbles: true }));
input.dispatchEvent(new Event("change", { bubbles: true }));
return reply(true, "files_attached", "", {
  count: transfer.files.length, accept: input.accept || "", multiple: Boolean(input.multiple),
});
""")


def attachment_state_js(expected: int) -> str:
    """Trạng thái thumbnail/upload ảnh trong composer sau khi file picker nhận file."""
    return _wrap(f"const expected = {int(expected)};\n" + r"""
const box = composer();
const root = box && (
  box.closest("form") || box.closest('[data-hatch-composer-input-row]')?.parentElement || box.parentElement
);
if (!root) return reply(false, "no_composer", "Không thấy ô nhập tin của Muse");
const fileCount = [...root.querySelectorAll('input[type="file"]')]
  .reduce((total, input) => total + ((input.files || {}).length || 0), 0);
const previews = root.querySelectorAll(
  'img[src^="blob:"], img[src^="data:"], [data-hatch-attachment], [data-testid*="attachment"], [data-testid*="upload-preview"]'
).length;
const busy = Boolean(root.querySelector('[aria-busy="true"], [role="progressbar"], [data-state="uploading"]'));
return reply(true, "attachment_state", "", {
  file_count: fileCount, previews, busy, ready: !busy && Math.max(fileCount, previews) >= expected,
});
""")


def count_js(key: str) -> str:
    """Số tin người dùng khớp khóa: tăng lên sau khi gửi = Muse đã nhận tin."""
    return _wrap(f"const key = {json.dumps(key)};\n" + r"""
const box = composer();
return reply(true, "count", "", { count: userMatches(key).length, composer_value: box ? box.value.length : -1 });
""")


def poll_js(key: str) -> str:
    """Lượt trả lời của tin người dùng mới nhất khớp khóa: chữ và video theo đúng thứ tự trên trang.

    `seq` xen kẽ {text} và {video: chỉ số, label, has_src}; chỉ số video theo thứ tự
    giống start_download_js. Muse đang làm việc (busy) khi có tin "Assistant đang nhập"
    (data-testid=hatch-chat-typing-indicator) hoặc dòng trạng thái dưới avatar ghi "Đang tạo video".
    """
    return _wrap(f"const key = {json.dumps(key)};\n" + r"""
const matches = userMatches(key);
if (!matches.length) return reply(false, "no_user_message", "Không thấy tin đã gửi trong chat Muse");
const anchor = matches[matches.length - 1];
const items = replyOf(anchor);
const seq = [];
const videos = [];
const texts = [];
let busy = false;
for (const m of items) {
  if (m.dataset.testid === "hatch-chat-typing-indicator") { busy = true; continue; }
  if (m.querySelector('[aria-busy="true"]') || m.getAttribute("aria-busy") === "true") busy = true;
  let buf = "";
  const flush = () => {
    const t = clean(buf).replace(/^Tin nhắn của Assistant:\s*/i, "");
    if (t) { seq.push({ text: t.slice(0, 600) }); texts.push(t.slice(0, 400)); }
    buf = "";
  };
  const walk = (node) => {
    for (const c of node.childNodes) {
      if (c.nodeType === 3) buf += c.textContent;
      else if (c.nodeType === 1) {
        if (c.hasAttribute("data-message-accessibility-surrogate")) continue;
        if (c.hasAttribute("data-hatch-video-wrapper")) {
          flush();
          const v = c.querySelector("video");
          const video = {
            video: videos.length,
            label: clean(c.getAttribute("aria-label")).slice(0, 200),
            // Muse 2026-12: ô kết quả chỉ có poster (data-hatch-video-poster); <video> chỉ mount trong
            // media viewer. Có poster = video đã tạo xong, start_download_js sẽ mở viewer để đọc blob.
            has_src: Boolean((v && (v.currentSrc || v.src)) || c.hasAttribute("data-hatch-video-poster")),
            ready_state: v ? v.readyState : -1,
          };
          videos.push(video);
          seq.push(video);
        } else {
          if (/^(P|DIV|LI|BR|H\d)$/.test(c.tagName)) buf += " ";
          walk(c);
        }
      }
    }
  };
  walk(m);
  flush();
}
const nav = document.querySelector('[data-hatch-avatar-stage="chat-nav"]');
const status = nav ? clean(nav.innerText) : "";
if (/đang tạo/i.test(status)) busy = true;
// Tin hiện trong chat ngay khi bấm Gửi (optimistic); "Vẫn đang gửi" dưới tin = server chưa nhận.
const anchorTail = clean((anchor.nextElementSibling || {}).innerText || "") + " " + clean(anchor.innerText).slice(-80);
const bodyTail = clean(document.body.innerText).slice(-3000);
const sending = /vẫn đang gửi|đang gửi/i.test(anchorTail) || /vẫn đang gửi/i.test(bodyTail);
// Thông báo lỗi có thể hiện ngoài lượt trả lời (toast/banner), vd. tạo video không khả dụng ở quốc gia/khu vực:
// gom các câu nhắc tới quốc gia/khu vực để runner quyết định (lọc kỹ bằng regex phía Python).
const notices = [];
for (const el of document.querySelectorAll('[role="alert"], [role="status"], [aria-live], [data-sonner-toast]')) {
  const t = clean(el.innerText);
  if (t) notices.push(t.slice(0, 300));
}
for (const part of bodyTail.split(/(?<=[.!?])\s+/)) {
  if (/quốc gia|khu vực|lãnh thổ|countr|region|territor|location/i.test(part)) notices.push(clean(part).slice(0, 300));
}
return reply(true, "poll", "", {
  seq, videos, texts, busy, sending, status: status.slice(0, 80), reply_count: items.length, path: location.pathname,
  notices: [...new Set(notices)].filter((t) => /quốc gia|khu vực|lãnh thổ|countr|region|territor|location/i.test(t)).slice(0, 5),
});
""")


def hover_missing_video_js(key: str) -> str:
    """Cuộn tới và hover lần lượt các ô video chưa có src.

    Muse hiện chỉ hydrate player sau khi con trỏ đi qua ô kết quả. Script lo phần cuộn/xác định
    tọa độ và phát event DOM; MuseClient còn gửi một mouse-move qua QWebEngineView để Chromium
    cập nhật trạng thái :hover bằng input của trang, kể cả khi cửa sổ điều khiển nằm ngoài màn hình.
    """
    return _wrap(f"const key = {json.dumps(key)};\n" + r"""
const matches = userMatches(key);
if (!matches.length) return reply(false, "no_user_message", "Không thấy tin đã gửi trong chat Muse");
const wrappers = replyOf(matches[matches.length - 1])
  .flatMap((m) => [...m.querySelectorAll("[data-hatch-video-wrapper]")]);
const missing = wrappers.filter((wrapper) => {
  const video = wrapper.querySelector("video");
  const source = video && (video.currentSrc || video.src || (video.querySelector("source") || {}).src || "");
  return !source;
});
if (!missing.length) return reply(true, "nothing_to_hover", "", { missing: 0 });

const state = store();
const cursorKey = "hover:" + key;
const cursor = Number(state[cursorKey] || 0) % missing.length;
state[cursorKey] = cursor + 1;
const wrapper = missing[cursor];
wrapper.scrollIntoView({ block: "center", inline: "center" });
const rect = wrapper.getBoundingClientRect();
if (rect.width <= 0 || rect.height <= 0) {
  return reply(false, "hidden_video", "Ô video chưa có kích thước", { missing: missing.length });
}
const x = Math.max(1, Math.min(innerWidth - 2, rect.left + rect.width / 2));
const y = Math.max(1, Math.min(innerHeight - 2, rect.top + rect.height / 2));
const target = document.elementFromPoint(x, y) || wrapper;
const init = { bubbles: true, cancelable: true, composed: true, clientX: x, clientY: y };
// Muse bind hover ở nhiều lớp khác nhau tùy phiên bản UI: có bản nghe ở
// wrapper, có bản nghe ở player con. Phát event cho cả hai để player hydrate.
for (const node of [...new Set([target, wrapper])]) {
  if (typeof PointerEvent === "function") {
    for (const type of ["pointerover", "pointerenter", "pointermove"]) {
      node.dispatchEvent(new PointerEvent(type, { ...init, pointerType: "mouse", isPrimary: true }));
    }
  }
  for (const type of ["mouseover", "mouseenter", "mousemove"]) {
    node.dispatchEvent(new MouseEvent(type, init));
  }
}
// Một số bản Muse chỉ mount player sau focus/click vào ô kết quả, không phản hồi
// synthetic mouse event. Click/focus ở mức wrapper và control con là fallback an toàn.
try { wrapper.focus({ preventScroll: true }); } catch (_) {}
try { target.focus({ preventScroll: true }); } catch (_) {}
try { wrapper.click(); } catch (_) {}
try { target.click(); } catch (_) {}
for (const control of wrapper.querySelectorAll('button, [role="button"]')) {
  try { control.click(); } catch (_) {}
}
return reply(true, "hovered_video", "", {
  x, y, missing: missing.length, video: wrappers.indexOf(wrapper),
  snapshot: wrapper.outerHTML.slice(0, 5000),
});
""")


def start_download_js(key: str, index: int, token: str) -> str:
    """Đọc blob của video thứ `index` trong lượt trả lời → base64 vào window.__ytsMuse[token]."""
    return _wrap(
        f"const key = {json.dumps(key)}; const index = {int(index)}; const token = {json.dumps(token)};\n" + r"""
const matches = userMatches(key);
if (!matches.length) return reply(false, "no_user_message", "Không thấy tin đã gửi trong chat Muse");
const wrappers = replyOf(matches[matches.length - 1]).flatMap((m) => [...m.querySelectorAll("[data-hatch-video-wrapper]")]);
const wrapper = wrappers[index];
if (!wrapper) return reply(false, "no_video", "Không thấy video trong câu trả lời của Muse");
wrapper.scrollIntoView({ block: "center" });
// Muse 2026-12 render poster-only cards: <video> chỉ mount trong media viewer (lightbox). Player trong
// QtWebEngine không giải mã được (DEMUXER_ERROR_NO_SUPPORTED_STREAMS) nhưng blob mp4 vẫn đọc được bytes.
let video = wrapper.querySelector("video");
if (!video) {
  const name = ((clean(wrapper.getAttribute("aria-label")).match(/[^\s\/\\]+\.mp4/i)) || [""])[0].toLowerCase();
  const dialog = [...document.querySelectorAll('[role="dialog"]')].find((d) => d.dataset.state !== "closed" && d.querySelector("video, [data-hatch-filmstrip-index]"));
  if (!dialog) {
    try { wrapper.click(); } catch (_) {}
    return reply(true, "viewer_opened", "", { step: "open", name });
  }
  const title = clean((dialog.querySelector("h2") || {}).textContent).toLowerCase();
  if (name && title !== name) {
    const nav = [...dialog.querySelectorAll("[data-hatch-filmstrip-index]")]
      .find((b) => clean(b.getAttribute("aria-label")).toLowerCase().includes(name));
    if (!nav) return reply(true, "viewer_opened", "", { step: "no_filmstrip", name, title });
    nav.click();
    return reply(true, "viewer_opened", "", { step: "navigate", name, title });
  }
  const v = dialog.querySelector("video");
  const vsrc = v ? (v.currentSrc || v.src || "") : "";
  // video cũ còn trên viewer trong lúc đổi sang video mới: chờ blob khác với lần đọc trước.
  if (!vsrc || vsrc === store().__lastViewerSrc) return reply(true, "viewer_opened", "", { step: "wait_src", name, title });
  store().__lastViewerSrc = vsrc;
  video = v;
}
const src = video ? (video.currentSrc || video.src || (video.querySelector("source") || {}).src || "") : "";
if (!src) return reply(false, "no_src", "Video chưa có dữ liệu");
const slot = { state: "loading", started_at: Date.now(), label: clean(wrapper.getAttribute("aria-label")) };
store()[token] = slot;
fetch(src)
  .then((r) => {
    if (!r.ok) throw new Error("HTTP " + r.status);
    return r.blob();
  })
  .then((blob) => new Promise((resolve, reject) => {
    slot.mime = blob.type || "video/mp4";
    slot.size = blob.size;
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result || ""));
    reader.onerror = () => reject(reader.error || new Error("FileReader lỗi"));
    reader.readAsDataURL(blob);
  }))
  .then((url) => {
    slot.b64 = url.slice(url.indexOf(",") + 1);
    slot.state = "done";
  })
  .catch((e) => {
    slot.state = "error";
    slot.error = String(e && e.message || e);
  });
return reply(true, "started", "", { label: slot.label, src_scheme: src.split(":")[0] });
""")


def read_chunk_js(token: str, offset: int, length: int) -> str:
    return _wrap(
        f"const token = {json.dumps(token)}; const offset = {int(offset)}; const length = {int(length)};\n" + r"""
const slot = store()[token];
if (!slot) return reply(false, "no_download", "Mất dữ liệu tải (trang Muse đã tải lại?)");
if (slot.state === "error") return reply(false, "download_error", slot.error || "Không đọc được video");
if (slot.state !== "done") return reply(true, "loading", "", { state: slot.state, size: slot.size || 0 });
return reply(true, "chunk", "", {
  state: "done", mime: slot.mime, size: slot.size, label: slot.label,
  total: slot.b64.length, chunk: slot.b64.slice(offset, offset + length),
});
""")


def release_js(token: str) -> str:
    """Xóa dữ liệu tạm và đóng media viewer (nếu đang mở) để lần tải sau mở lại sạch."""
    return _wrap(f"const token = {json.dumps(token)};\n" + r"""
delete store()[token];
const dialog = [...document.querySelectorAll('[role="dialog"][data-hatch-media-lightbox]')]
  .find((d) => d.dataset.state !== "closed");
if (dialog) {
  const close = [...dialog.querySelectorAll("button")]
    .find((b) => /close|đóng/i.test(b.getAttribute("aria-label") || ""));
  if (close) close.click();
  else document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", code: "Escape", keyCode: 27, bubbles: true }));
}
return reply(true, "released", "");
""")


# Hộp thoại Cài đặt (mở bằng phím Ctrl+, thật; sự kiện JS giả không mở được menu/hộp thoại).
# Mục Mức sử dụng: thanh [role=progressbar] thứ nhất là Free plan (hạn mức tuần), thứ hai là Additional tokens;
# tài khoản không có tokens chỉ có 1 thanh (kiểm chứng 2026-10-13). Hộp thoại hiện trước, mục này hiện sau một chút.
# Không dựa vào chữ vì giao diện Muse có thể là tiếng Việt; chữ của từng dòng chỉ để đọc ngày đặt lại.
USAGE_JS = _wrap(r"""
const dialogs = [...document.querySelectorAll('[role="dialog"]')];
const dialog = dialogs.find((d) => d.querySelector('[role="progressbar"]'));
if (!dialog) return reply(false, dialogs.length ? "loading" : "no_dialog", "Chưa thấy mục Mức sử dụng", { dialogs: dialogs.length });
const rows = [...dialog.querySelectorAll('[role="progressbar"]')].map((bar) => {
  let row = bar;
  while (row.parentElement && row.parentElement !== dialog && !/%/.test(row.innerText || "")) row = row.parentElement;
  return { percent: Number(bar.getAttribute("aria-valuenow")), text: clean(row.innerText) };
});
return reply(rows.length > 0, rows.length ? "usage" : "loading", "", { rows });
""")

USAGE_DIALOG_OPEN_JS = _wrap(r"""
return reply(true, "dialog", "", { open: document.querySelectorAll('[role="dialog"]').length > 0 });
""")
