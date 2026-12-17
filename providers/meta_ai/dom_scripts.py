"""JavaScript điều khiển trang chat meta.ai qua DOM.

Selector lấy từ khảo sát trang thật (2026-10-15), không dùng class Tailwind sinh động:
- đã đăng nhập: [data-testid=user-menu-button]; chưa đăng nhập: [data-testid=login-button] + hộp "Đăng nhập để bắt đầu"
- ô nhập: div[contenteditable][data-testid=composer-input] là Lexical editor (có textarea cùng testid
  render sẵn trước khi hydrate, rộng 0); paste/execCommand giả không ăn, ghi thẳng editor state.
- nút gửi: [data-testid=composer-send-button]; đang trả lời thì thay bằng [data-testid=composer-stop-button]
- chế độ: [data-testid=composer-mode-dropdown-button] (Radix, mở bằng pointerdown) →
  [data-testid=composer-mode-option-think_hard] ("Suy nghĩ") / think_fast ("Tức thì")
- tin chat: [data-message-item=true]; tin người dùng có thêm data-user-message
- trả lời: [data-testid=assistant-message]; khối suy nghĩ [data-testid=thinking-status],
  [data-testid=subagent-cot-list] (không tính vào chữ trả lời: có thể nhắc lại mã)
- video kết quả: <video> src https://scontent.xx.fbcdn.net/....mp4 (1280×720, 10s), fetch được từ trang.

CHƯA TEST APP CHẠY THỰC TẾ VỚI META.AI: các script này mới chạy thử phần đọc (poll/count) trên Chrome,
chưa chạy trong QtWebEngine với tài khoản đã đăng nhập.

Mọi script trả JSON string { ok, code, message, data }; việc async ghi vào window.__ytsMeta rồi Python đọc dần.
"""

from __future__ import annotations

import json

_COMMON = r"""
const clean = (v) => String(v || "").replace(/\s+/g, " ").trim();
const norm = (v) => String(v || "").normalize("NFC").toLowerCase().replace(/[^\p{L}\p{N}]/gu, "");
const composer = () => document.querySelector('div[contenteditable="true"][data-testid="composer-input"]');
const sendButton = () => document.querySelector('[data-testid="composer-send-button"]');
const stopButton = () => document.querySelector('[data-testid="composer-stop-button"]');
const messages = () => [...document.querySelectorAll('[data-message-item="true"]')];
const isUser = (m) => m.hasAttribute("data-user-message");
const userMatches = (key) => messages().filter((m) => isUser(m) && norm(m.textContent).includes(key));
const replyOf = (anchor) => {
  const all = messages();
  const out = [];
  for (let i = all.indexOf(anchor) + 1; i < all.length; i++) {
    if (isUser(all[i])) break;
    out.push(all[i]);
  }
  return out;
};
const SKIP = '[data-testid="thinking-status"], [data-testid="subagent-cot-list"], button';
const reply = (ok, code, message, data) => JSON.stringify({ ok, code, message, data: data ?? null });
const store = () => (window.__ytsMeta = window.__ytsMeta || {});
const videoSrc = (v) => (v ? v.currentSrc || v.src || (v.querySelector("source") || {}).src || "" : "");
"""


def _wrap(body: str) -> str:
    return "(() => {\n" + _COMMON + "\ntry {\n" + body + "\n} catch (e) { return reply(false, 'exception', String(e && e.stack || e)); }\n})()"


STATE_JS = _wrap(r"""
const onMeta = /(^|\.)meta\.ai$/i.test(location.hostname);
const box = composer();
const composerReady = Boolean(box && box.getBoundingClientRect().width > 0 && box.__lexicalEditor);
const userMenu = Boolean(document.querySelector('[data-testid="user-menu-button"]'));
const loginButton = Boolean(document.querySelector('[data-testid="login-button"]'));
const loginUrl = /login|signin|sign-in|auth/i.test(location.pathname) || !onMeta;
return reply(true, "state", "", {
  url: location.href,
  path: location.pathname,
  ready_state: document.readyState,
  visibility: document.visibilityState,
  composer_ready: composerReady,
  logged_in: onMeta && userMenu && composerReady && !loginButton,
  not_logged_in: (loginButton || loginUrl) && !userMenu && document.readyState === "complete",
  messages: messages().length,
});
""")


# Chế độ "Suy nghĩ" (video đẹp hơn: Meta viết lại prompt thành kịch bản chi tiết). Hai bước vì menu Radix
# mở bất đồng bộ: lần 1 mở menu, lần 2 bấm think_hard (bấm khi đã chọn thì vẫn giữ nguyên và đóng menu).
MODE_JS = _wrap(r"""
const option = document.querySelector('[data-testid="composer-mode-option-think_hard"]');
if (option) {
  const was = option.getAttribute("aria-checked") === "true";
  option.click();
  return reply(true, "selected", "", { was_checked: was });
}
const trigger = document.querySelector('[data-testid="composer-mode-dropdown-button"]');
if (!trigger) return reply(true, "no_mode", "Không thấy nút chọn chế độ (giữ chế độ hiện tại)");
trigger.dispatchEvent(new PointerEvent("pointerdown", { bubbles: true, cancelable: true, button: 0, pointerType: "mouse" }));
return reply(true, "opening", "", { label: clean(trigger.innerText) });
""")


def fill_js(message: str) -> str:
    """Ghi tin vào Lexical editor (mỗi dòng 1 đoạn); không cần focus nên chạy được ở cửa sổ ngoài màn hình."""
    return _wrap(f"const message = {json.dumps(message)};\n" + r"""
const box = composer();
if (!box) return reply(false, "no_composer", "Không thấy ô nhập tin của Meta AI");
const editor = box.__lexicalEditor;
if (!editor) return reply(false, "no_editor", "Ô nhập Meta AI chưa sẵn sàng");
const current = editor.getEditorState().toJSON();
const paragraph = (text) => ({
  children: text ? [{ detail: 0, format: 0, mode: "normal", style: "", text, type: "text", version: 1 }] : [],
  direction: null, format: "", indent: 0, type: "paragraph", version: 1, textFormat: 0, textStyle: "",
});
const state = { root: { ...current.root, children: message.split("\n").map(paragraph) } };
editor.setEditorState(editor.parseEditorState(JSON.stringify(state)));
return reply(true, "filled", "", { length: message.length });
""")


def submit_js(message: str) -> str:
    """Bấm Gửi khi ô nhập đúng là tin cần gửi (so theo chữ/số, bỏ khác biệt xuống dòng)."""
    return _wrap(f"const message = {json.dumps(message)};\n" + r"""
const box = composer();
if (!box) return reply(false, "no_composer", "Không thấy ô nhập tin của Meta AI");
if (norm(box.textContent) !== norm(message)) {
  return reply(false, "value_changed", "Nội dung ô nhập chưa khớp tin cần gửi", { have: norm(box.textContent).length, want: norm(message).length });
}
const button = sendButton();
if (!button) return reply(false, "no_send_button", "Không thấy nút Gửi của Meta AI");
if (button.disabled) return reply(false, "send_disabled", "Nút Gửi đang bị khóa (Meta AI có thể đang bận)");
button.click();
return reply(true, "submitted", "");
""")


def count_js(key: str) -> str:
    return _wrap(f"const key = {json.dumps(key)};\n" + r"""
const box = composer();
return reply(true, "count", "", { count: userMatches(key).length, composer_value: box ? box.textContent.length : -1 });
""")


def poll_js(key: str) -> str:
    """Lượt trả lời của tin người dùng mới nhất khớp khóa: chữ và video theo đúng thứ tự trên trang.

    Cùng định dạng với Muse: seq xen kẽ {text} và {video: chỉ số, label, has_src}. Meta đang trả lời
    khi có nút Dừng (composer-stop-button).
    """
    return _wrap(f"const key = {json.dumps(key)};\n" + r"""
const matches = userMatches(key);
if (!matches.length) return reply(false, "no_user_message", "Không thấy tin đã gửi trong chat Meta AI");
const anchor = matches[matches.length - 1];
const items = replyOf(anchor);
const seq = [];
const videos = [];
const texts = [];
let buf = "";
const flush = () => {
  const t = clean(buf);
  if (t) { seq.push({ text: t.slice(0, 600) }); texts.push(t.slice(0, 400)); }
  buf = "";
};
const walk = (node) => {
  for (const c of node.childNodes) {
    if (c.nodeType === 3) buf += c.textContent;
    else if (c.nodeType === 1) {
      if (c.matches(SKIP)) continue;
      if (c.tagName === "VIDEO") {
        flush();
        const video = { video: videos.length, label: "", has_src: /^(https?|blob):/.test(videoSrc(c)), ready_state: c.readyState };
        videos.push(video);
        seq.push(video);
      } else {
        if (/^(P|DIV|LI|BR|H\d)$/.test(c.tagName)) buf += " ";
        walk(c);
      }
    }
  }
};
for (const m of items) { walk(m); flush(); }
const thinking = document.querySelector('[data-testid="thinking-status"]');
const status = thinking && items.some((m) => m.contains(thinking)) ? clean(thinking.innerText).slice(0, 80) : "";
// Chưa có tin trả lời và không có nút Dừng: Meta chưa nhận tin (runner tự gửi lại sau một lúc).
const busy = Boolean(stopButton());
return reply(true, "poll", "", {
  seq, videos, texts, busy, sending: false, status, reply_count: items.length, path: location.pathname,
});
""")


def start_download_js(key: str, index: int, token: str, asset_id: str = "") -> str:  # asset_id: chỉ Muse dùng
    """Tải video thứ `index` trong lượt trả lời (fetch từ trang, có cookie) → base64 vào window.__ytsMeta[token]."""
    return _wrap(
        f"const key = {json.dumps(key)}; const index = {int(index)}; const token = {json.dumps(token)};\n" + r"""
const matches = userMatches(key);
if (!matches.length) return reply(false, "no_user_message", "Không thấy tin đã gửi trong chat Meta AI");
const list = replyOf(matches[matches.length - 1]).flatMap((m) => [...m.querySelectorAll("video")].filter((v) => !v.closest(SKIP)));
const video = list[index];
if (!video) return reply(false, "no_video", "Không thấy video trong câu trả lời của Meta AI");
const src = videoSrc(video);
if (!src) return reply(false, "no_src", "Video chưa có dữ liệu");
const slot = { state: "loading", started_at: Date.now(), label: decodeURIComponent((src.split("?")[0].split("/").pop() || "")).slice(0, 120) };
store()[token] = slot;
fetch(src, { credentials: "include" })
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
if (!slot) return reply(false, "no_download", "Mất dữ liệu tải (trang Meta AI đã tải lại?)");
if (slot.state === "error") return reply(false, "download_error", slot.error || "Không đọc được video");
if (slot.state !== "done") return reply(true, "loading", "", { state: slot.state, size: slot.size || 0 });
return reply(true, "chunk", "", {
  state: "done", mime: slot.mime, size: slot.size, label: slot.label,
  total: slot.b64.length, chunk: slot.b64.slice(offset, offset + length),
});
""")


def release_js(token: str) -> str:
    return _wrap(f"const token = {json.dumps(token)};\ndelete store()[token];\nreturn reply(true, 'released', '');")
