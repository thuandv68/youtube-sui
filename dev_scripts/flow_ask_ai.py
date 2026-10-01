"""Hỏi AI "Trình tạo công cụ" của Google Flow bằng profile đăng nhập của app.

Chỉ phục vụ nghiên cứu, không import vào workflow chính. Dùng profile Google Flow của app
(tài khoản đăng nhập ở tab "Đăng nhập Google Flow") thay vì Chrome.

Cách chạy (đóng app youtube-suite trước vì dùng chung profile):
    python dev_scripts/flow_ask_ai.py --url <URL tool hoặc trang Flow> --inspect
    python dev_scripts/flow_ask_ai.py --url <URL tool ở chế độ Chỉnh sửa> --ask "Câu hỏi..."
    python dev_scripts/flow_ask_ai.py --ask-file question.txt
    python dev_scripts/flow_ask_ai.py --url <link shared/tool> --click "Dùng thử trong một dự án" --inspect

--url mặc định là tool_url trong data/generation_settings.json. --inspect chỉ mở trang, in URL cuối
cùng, các nút/ô nhập nhìn thấy và nội dung trang rồi thoát. --ask gõ câu hỏi vào ô chat của trình
tạo công cụ (tự bấm tab "Chỉnh sửa" nếu có), bấm gửi, chờ câu trả lời ổn định rồi in phần mới.
Kết quả lưu ở data/logs/flow_ai/flow_ai_<thời gian>.txt.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QTimer, QUrl
from PySide6.QtWebEngineCore import QWebEnginePage
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import QApplication

from app.paths import google_flow_profile_dir, user_data_dir
from app.settings_service import load_settings
from infrastructure.browser.controller import BrowserController
from infrastructure.browser.identity import apply_chrome_identity
from infrastructure.proxy.proxy_service import apply_app_proxy

PREFIX = "CHỈ TRẢ LỜI CÂU HỎI, KHÔNG SỬA BẤT KỲ FILE CODE NÀO CỦA TOOL. "
ANSWER_TIMEOUT_SEC = 240
STABLE_SEC = 12

# Liệt kê phần tử tương tác nhìn thấy để biết cấu trúc trang khi Flow đổi giao diện.
INSPECT_JS = r"""
(() => {
  const vis = el => { const r = el.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
  const items = [...document.querySelectorAll('button, [role=button], [role=tab], textarea, input, [contenteditable=true]')]
    .filter(vis).slice(0, 120).map(el => ({
      tag: el.tagName.toLowerCase(), role: el.getAttribute('role') || '',
      label: (el.getAttribute('aria-label') || el.innerText || el.getAttribute('placeholder') || '').trim().slice(0, 60),
    }));
  return JSON.stringify({ url: location.href, title: document.title, items, text: document.body.innerText.slice(-6000) });
})()
"""

CLICK_TAB_JS = r"""
(() => {
  const want = %s;
  const el = [...document.querySelectorAll('button, [role=tab], [role=button]')]
    .find(e => want.includes((e.innerText || '').trim()));
  if (!el) return 'no-tab';
  el.click();
  return 'clicked';
})()
"""

# Ô chat của trình tạo công cụ: textarea/contenteditable nhìn thấy, ưu tiên cái nằm dưới cùng.
TYPE_JS = r"""
(() => {
  const text = %s;
  const vis = el => { const r = el.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
  const boxes = [...document.querySelectorAll('textarea, [contenteditable=true]')].filter(vis)
    .sort((a, b) => b.getBoundingClientRect().top - a.getBoundingClientRect().top);
  const box = boxes[0];
  if (!box) return JSON.stringify({ ok: false, why: 'no-input' });
  box.focus();
  if (box.tagName === 'TEXTAREA') {
    const setter = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value').set;
    setter.call(box, text);
    box.dispatchEvent(new Event('input', { bubbles: true }));
  } else {
    const dt = new DataTransfer();
    dt.setData('text/plain', text);
    box.dispatchEvent(new ClipboardEvent('paste', { clipboardData: dt, bubbles: true, cancelable: true }));
  }
  return JSON.stringify({ ok: true, tag: box.tagName, before: document.body.innerText.length });
})()
"""

SEND_JS = r"""
(() => {
  const vis = el => { const r = el.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
  const boxes = [...document.querySelectorAll('textarea, [contenteditable=true]')].filter(vis)
    .sort((a, b) => b.getBoundingClientRect().top - a.getBoundingClientRect().top);
  const box = boxes[0];
  if (!box) return 'no-input';
  const br = box.getBoundingClientRect();
  // Nút gửi: nút nhìn thấy gần ô nhập nhất (thường là icon mũi tên bên phải/dưới).
  const buttons = [...document.querySelectorAll('button')].filter(vis).filter(b => !b.disabled);
  let best = null, bestDist = 1e9;
  for (const b of buttons) {
    const r = b.getBoundingClientRect();
    const label = ((b.getAttribute('aria-label') || '') + ' ' + (b.innerText || '')).toLowerCase();
    if (/close|đóng|bug/.test(label)) continue;
    const dx = Math.max(0, br.left - r.right, r.left - br.right);
    const dy = Math.max(0, br.top - r.bottom, r.top - br.bottom);
    const d = dx + dy + (/send|gửi|arrow/.test(label) ? -500 : 0);
    if (d < bestDist) { best = b; bestDist = d; }
  }
  if (!best || bestDist > 120) {
    box.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', code: 'Enter', keyCode: 13, bubbles: true }));
    return 'enter';
  }
  best.click();
  return 'clicked:' + ((best.getAttribute('aria-label') || best.innerText || '').trim().slice(0, 30));
})()
"""

TEXT_JS = "document.body.innerText"

CLICK_TEXT_JS = r"""
(() => {
  const want = %s.trim().toLowerCase();
  const vis = el => { const r = el.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
  const els = [...document.querySelectorAll('button, a, [role=button], [role=tab], [role=menuitem], [role=option], li')]
    .filter(vis).filter(e => (e.innerText || e.getAttribute('aria-label') || '').trim().toLowerCase().includes(want));
  if (!els.length) return 'not-found';
  els.sort((a, b) => (a.innerText || '').length - (b.innerText || '').length);
  els[0].click();
  return 'clicked: ' + (els[0].innerText || els[0].getAttribute('aria-label') || '').trim().slice(0, 60);
})()
"""


class Asker:
    def __init__(self, url: str, question: str, inspect_only: bool, out_path: Path, clicks: list[str] | None = None) -> None:
        self.url = url
        self.clicks = list(clicks or [])
        self.question = question
        self.inspect_only = inspect_only
        self.out_path = out_path
        self.view = QWebEngineView()
        self.view.resize(1500, 950)
        self.controller = BrowserController(self.view, google_flow_profile_dir(), profile_name="FootageFinderGoogleFlowProfile")
        apply_chrome_identity(self.controller.profile)
        self.page: QWebEnginePage = self.view.page()
        self.base_text = ""
        self.last_text = ""
        self.last_change = 0.0
        self.started = 0.0
        self.lines: list[str] = []

    def log(self, message: str) -> None:
        line = f"[{datetime.now():%H:%M:%S}] {message}"
        print(line, flush=True)
        self.lines.append(line)

    def js(self, script: str, callback: Callable[[Any], None]) -> None:
        self.page.runJavaScript(script, 0, callback)

    def start(self) -> None:
        self.view.show()
        self.page.loadFinished.connect(self.on_loaded)
        self.log(f"Mở {self.url}")
        self.page.load(QUrl(self.url))

    def on_loaded(self, ok: bool) -> None:
        self.page.loadFinished.disconnect(self.on_loaded)
        self.log(f"loadFinished ok={ok} url={self.page.url().toString()}")
        QTimer.singleShot(8000, self.inspect)

    def inspect(self) -> None:
        def done(raw: Any) -> None:
            info = json.loads(raw) if isinstance(raw, str) else {}
            self.log(f"URL cuối: {info.get('url')} · title: {info.get('title')}")
            for item in info.get("items", []):
                self.log(f"  {item['tag']}{'[' + item['role'] + ']' if item['role'] else ''}: {item['label']}")
            if self.clicks:
                target = self.clicks.pop(0)

                def clicked(result: Any) -> None:
                    self.log(f"Bấm '{target}': {result}")
                    QTimer.singleShot(8000, self.inspect)

                self.js(CLICK_TEXT_JS % json.dumps(target), clicked)
                return
            if self.inspect_only:
                self.log("----- nội dung trang (cuối) -----\n" + str(info.get("text", "")))
                self.finish()
                return
            self.js(CLICK_TAB_JS % json.dumps(["Chỉnh sửa", "Edit"]), self.after_tab)

        self.js(INSPECT_JS, done)

    def after_tab(self, result: Any) -> None:
        self.log(f"Tab Chỉnh sửa: {result}")
        QTimer.singleShot(6000 if result == "clicked" else 500, self.type_question)

    def type_question(self) -> None:
        def typed(raw: Any) -> None:
            info = json.loads(raw) if isinstance(raw, str) else {}
            self.log(f"Nhập câu hỏi: {info}")
            if not info.get("ok"):
                self.finish()
                return
            QTimer.singleShot(1500, self.send)

        self.js(TYPE_JS % json.dumps(PREFIX + self.question), typed)

    def send(self) -> None:
        def sent(result: Any) -> None:
            self.log(f"Gửi: {result}")
            self.started = time.monotonic()
            self.last_change = self.started
            QTimer.singleShot(3000, self.poll)

        def before(text: Any) -> None:
            self.base_text = str(text or "")
            self.last_text = self.base_text
            self.js(SEND_JS, sent)

        self.js(TEXT_JS, before)

    def poll(self) -> None:
        def got(text: Any) -> None:
            text = str(text or "")
            now = time.monotonic()
            if text != self.last_text:
                self.last_text = text
                self.last_change = now
            waited = now - self.started
            if (now - self.last_change >= STABLE_SEC and text != self.base_text) or waited > ANSWER_TIMEOUT_SEC:
                self.log(f"Câu trả lời (sau {int(waited)}s):\n{_new_part(self.base_text, text)}")
                self.finish()
                return
            QTimer.singleShot(3000, self.poll)

        self.js(TEXT_JS, got)

    def finish(self) -> None:
        self.out_path.parent.mkdir(parents=True, exist_ok=True)
        self.out_path.write_text("\n".join(self.lines), encoding="utf-8")
        print(f"Đã lưu {self.out_path}", flush=True)
        QTimer.singleShot(500, QApplication.instance().quit)


def _new_part(before: str, after: str) -> str:
    """Phần văn bản mới xuất hiện sau khi gửi (bỏ phần chung ở đầu)."""
    index = 0
    limit = min(len(before), len(after))
    while index < limit and before[index] == after[index]:
        index += 1
    return after[index:].strip() or after[-4000:]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--url", default="")
    parser.add_argument("--ask", default="")
    parser.add_argument("--ask-file", default="")
    parser.add_argument("--inspect", action="store_true")
    parser.add_argument("--click", action="append", default=[], help="Bấm phần tử có chữ này trước khi hỏi/in (lặp được)")
    args = parser.parse_args()

    url = args.url
    if not url:
        try:
            url = json.loads((user_data_dir() / "generation_settings.json").read_text(encoding="utf-8")).get("tool_url", "")
        except (OSError, ValueError):
            url = ""
    if not url:
        print("Thiếu --url")
        return 2
    question = Path(args.ask_file).read_text(encoding="utf-8") if args.ask_file else args.ask
    if not args.inspect and not question.strip():
        print("Cần --ask/--ask-file hoặc --inspect")
        return 2

    apply_app_proxy(load_settings())
    app = QApplication(sys.argv)
    out = user_data_dir() / "logs" / "flow_ai" / f"flow_ai_{datetime.now():%Y%m%d_%H%M%S}.txt"
    asker = Asker(url, question.strip(), args.inspect, out, args.click)
    asker.start()
    QTimer.singleShot((ANSWER_TIMEOUT_SEC + 90) * 1000, app.quit)
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
