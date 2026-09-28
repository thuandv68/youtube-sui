"""Test true fetch metadata detail Envato bằng browser profile đã login.

File này chỉ phục vụ thử nghiệm, không được import vào workflow chính.

Cách chạy:
    python dev_scripts/test_envato_detail_true_fetch.py 80cd73bf-624e-4db5-b345-ec07ed1bb5c9

Hoặc truyền nguyên detail URL:
    python dev_scripts/test_envato_detail_true_fetch.py "https://app.envato.com/search/stock-video/80cd73bf-624e-4db5-b345-ec07ed1bb5c9"
"""

from __future__ import annotations

import json
import sys
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

from PySide6.QtCore import QTimer, QUrl
from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)


APP_ROOT = Path(__file__).resolve().parents[1]
PROFILE_DIR = APP_ROOT / "data" / "browser_profile"
REPORT_DIR = APP_ROOT / "output" / "detail_true_fetch"
ORIGIN_URL = "https://app.envato.com/"


TRUE_FETCH_SCRIPT_TEMPLATE = r"""
(() => {{
  const detailUrl = {detail_url_json};
  const MAX_BODY_CHARS = 1800000;
  const clean = (value) => String(value || "").replace(/\s+/g, " ").trim();
  const decodeHtml = (value) => {{
    const textarea = document.createElement("textarea");
    textarea.innerHTML = String(value || "");
    return textarea.value;
  }};
  const stripTags = (html) => clean(decodeHtml(String(html || "")
    .replace(/<script[\s\S]*?<\/script>/gi, " ")
    .replace(/<style[\s\S]*?<\/style>/gi, " ")
    .replace(/<[^>]+>/g, " ")));
  const around = (text, term, before = 240, length = 900) => {{
    const idx = String(text || "").toLowerCase().indexOf(String(term || "").toLowerCase());
    if (idx < 0) return "";
    const start = Math.max(0, idx - before);
    return clean(text.slice(start, start + length));
  }};
  const count = (text, pattern) => {{
    try {{
      return (String(text || "").match(new RegExp(pattern, "gi")) || []).length;
    }} catch {{
      return 0;
    }}
  }};
  const firstMatch = (text, patterns) => {{
    for (const pattern of patterns) {{
      const match = String(text || "").match(pattern);
      if (match && match[1]) return clean(decodeHtml(match[1]));
    }}
    return "";
  }};
  const parseJsonLdBlocks = (html) => {{
    const blocks = [];
    const pattern = /<script[^>]+type=["']application\/ld\+json["'][^>]*>([\s\S]*?)<\/script>/gi;
    let match = null;
    while ((match = pattern.exec(html))) {{
      try {{
        blocks.push(JSON.parse(decodeHtml(match[1]).trim()));
      }} catch (error) {{
        blocks.push({{ parse_error: String(error && (error.message || error)), sample: clean(match[1]).slice(0, 600) }});
      }}
    }}
    return blocks;
  }};
  const parseDescriptionFromText = (text) => {{
    const detailsIndex = text.indexOf("Details");
    const similarIndex = text.indexOf("Similar by", detailsIndex >= 0 ? detailsIndex : 0);
    const source = detailsIndex >= 0
      ? text.slice(detailsIndex, similarIndex >= 0 ? similarIndex : detailsIndex + 1800)
      : text;
    const compact = source
      .replace(/^Details\s*/i, "")
      .replace(/Length\s+\d+\s+seconds\s+/i, "")
      .replace(/Resolution\s+\d+\s+x\s+\d+\s+/i, "")
      .replace(/Frame Rate\s+[\d.]+\s+fps\s+/i, "")
      .replace(/Alpha Channel\s+(Yes|No)\s+/i, "")
      .replace(/Looped\s+(Yes|No)\s+/i, "");
    const sentenceMatch = compact.match(/([A-Z][^.!?]{{30,900}}[.!?](?:\s+[A-Z][^.!?]{{20,500}}[.!?])?)/);
    return clean(sentenceMatch ? sentenceMatch[1] : compact).slice(0, 1100);
  }};
  const analyzeBody = (body, response) => {{
    const text = stripTags(body);
    const jsonLd = parseJsonLdBlocks(body);
    const jsonLdDescription = firstMatch(JSON.stringify(jsonLd), [
      /"description"\s*:\s*"([^"]+)"/i
    ]);
    const title = firstMatch(body, [
      /data-cy="idp-title"[^>]*>([^<]+)</i,
      /data-analytics-item_title="([^"]+)"/i,
      /<meta[^>]+property=["']og:title["'][^>]+content=["']([^"']+)["']/i,
      /<title[^>]*>([^<]+)<\/title>/i
    ]).replace(/\s*-\s*Envato\s*$/i, "");
    const itemId = firstMatch(body, [
      /data-analytics-item_id="([^"]+)"/i,
      /"itemUuid"\s*,\s*"([^"]+)"/i,
      /"itemUuid"\s*:\s*"([^"]+)"/i
    ]) || detailUrl.split("/").filter(Boolean).pop();
    const description = jsonLdDescription || firstMatch(body, [
      /<meta[^>]+name=["']description["'][^>]+content=["']([^"']+)["']/i,
      /<meta[^>]+property=["']og:description["'][^>]+content=["']([^"']+)["']/i,
      /"description"\s*:\s*"([^"]+)"/i
    ]) || parseDescriptionFromText(text);
    return {{
      ok: true,
      fetch_url: detailUrl,
      final_url: response.url,
      status: response.status,
      redirected: response.redirected,
      content_type: response.headers.get("content-type") || "",
      body_length: body.length,
      text_length: text.length,
      analysis: {{
        description_count: count(body, "description"),
        tags_count: count(body, "\\btags?\\b"),
        item_title_attr_count: count(body, "data-analytics-item_title"),
        item_id_attr_count: count(body, "data-analytics-item_id"),
        idp_title_count: count(body, "data-cy=.idp-title."),
        stock_video_count: count(body, "stock-video"),
        json_ld_count: jsonLd.length
      }},
      metadata: {{
        item_id: itemId,
        title,
        description
      }},
      debug: {{
        around_title: title ? around(text, title) : "",
        around_description_word: around(body, "description"),
        around_details_text: around(text, "Details", 0, 900),
        around_show_all_tags: around(text, "Show all tags"),
        body_sample: clean(body.slice(0, 1600)),
        text_sample: text.slice(0, 1800),
        json_ld: jsonLd.slice(0, 5)
      }}
    }};
  }};

  window.__footageTrueFetchReport = {{
    ok: false,
    running: true,
    fetch_url: detailUrl,
    started_at: new Date().toISOString()
  }};

  fetch(detailUrl, {{
    method: "GET",
    credentials: "include",
    cache: "no-store",
    redirect: "follow",
    headers: {{
      "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"
    }}
  }})
    .then(async (response) => {{
      const body = (await response.text()).slice(0, MAX_BODY_CHARS);
      window.__footageTrueFetchReport = analyzeBody(body, response);
    }})
    .catch((error) => {{
      window.__footageTrueFetchReport = {{
        ok: false,
        running: false,
        fetch_url: detailUrl,
        error: String(error && (error.stack || error.message || error))
      }};
    }});

  return "started";
}})();
"""


GET_TRUE_FETCH_REPORT_SCRIPT = r"""
(() => JSON.stringify(window.__footageTrueFetchReport || {
  ok: false,
  running: false,
  error: "Chưa có report true fetch."
}))();
"""


def build_detail_url(value: str) -> str:
    """Nhận item_id hoặc URL detail Envato và trả về URL detail chuẩn."""
    value = value.strip()
    if value.startswith("http://") or value.startswith("https://"):
        return value
    parsed = urlparse(value)
    if parsed.path:
        value = parsed.path.rsplit("/", 1)[-1]
    return f"https://app.envato.com/search/stock-video/{value}"


class DetailTrueFetchWindow(QWidget):
    """Cửa sổ test true fetch detail metadata."""

    def __init__(self, initial_value: str) -> None:
        super().__init__()
        self.setWindowTitle("Envato Detail True Fetch Test")
        self.resize(1280, 820)
        self.latest_report: dict = {}
        self.poll_count = 0

        PROFILE_DIR.mkdir(parents=True, exist_ok=True)
        REPORT_DIR.mkdir(parents=True, exist_ok=True)

        self.profile = QWebEngineProfile("FootageFinderTrueFetchProfile", self)
        self.profile.setPersistentStoragePath(str(PROFILE_DIR))
        self.profile.setCachePath(str(PROFILE_DIR / "cache"))
        self.profile.setPersistentCookiesPolicy(QWebEngineProfile.ForcePersistentCookies)

        self.view = QWebEngineView()
        self.page = QWebEnginePage(self.profile, self.view)
        self.view.setPage(self.page)
        self.view.setZoomFactor(0.55)

        self.input_edit = QLineEdit(build_detail_url(initial_value))
        self.open_origin_btn = QPushButton("Open Envato Origin")
        self.fetch_btn = QPushButton("Run True Fetch")
        self.save_btn = QPushButton("Save Report")
        self.output = QTextEdit()
        self.output.setReadOnly(True)

        top = QHBoxLayout()
        top.addWidget(QLabel("Detail URL / Item ID"))
        top.addWidget(self.input_edit, 1)
        top.addWidget(self.open_origin_btn)
        top.addWidget(self.fetch_btn)
        top.addWidget(self.save_btn)

        layout = QVBoxLayout(self)
        layout.addLayout(top)
        layout.addWidget(self.view, 3)
        layout.addWidget(self.output, 2)

        self.open_origin_btn.clicked.connect(self.open_origin)
        self.fetch_btn.clicked.connect(self.run_true_fetch)
        self.save_btn.clicked.connect(self.save_report)
        self.view.loadFinished.connect(self._on_origin_load_finished)

        self.open_origin()

    def open_origin(self) -> None:
        self.output.append(f"\nOPEN ORIGIN: {ORIGIN_URL}")
        self.view.load(QUrl(ORIGIN_URL))

    def _on_origin_load_finished(self, ok: bool) -> None:
        self.output.append(f"ORIGIN LOAD FINISHED: ok={ok}, url={self.view.url().toString()}")

    def run_true_fetch(self) -> None:
        detail_url = build_detail_url(self.input_edit.text())
        self.input_edit.setText(detail_url)
        current_url = self.view.url().toString()
        if not current_url.startswith(ORIGIN_URL):
            self.output.append("Origin chưa sẵn sàng, đang mở app.envato.com trước.")
            self.open_origin()
            QTimer.singleShot(2400, self.run_true_fetch)
            return
        self.output.append(f"\nTRUE FETCH: {detail_url}")
        script = TRUE_FETCH_SCRIPT_TEMPLATE.format(detail_url_json=json.dumps(detail_url))
        self.page.runJavaScript(script, self._on_fetch_started)

    def _on_fetch_started(self, raw: object) -> None:
        self.output.append(f"FETCH STARTED: {raw}")
        self.poll_count = 0
        QTimer.singleShot(700, self._poll_report)

    def _poll_report(self) -> None:
        self.poll_count += 1
        self.page.runJavaScript(GET_TRUE_FETCH_REPORT_SCRIPT, self._handle_polled_report)

    def _handle_polled_report(self, raw: object) -> None:
        try:
            report = json.loads(raw if isinstance(raw, str) else "{}")
        except json.JSONDecodeError:
            report = {"ok": False, "running": False, "parse_error": str(raw)[:1000]}
        if report.get("running") and self.poll_count < 30:
            QTimer.singleShot(700, self._poll_report)
            return
        self.latest_report = report
        self._render_report(report)

    def _render_report(self, report: dict) -> None:
        metadata = report.get("metadata") if isinstance(report.get("metadata"), dict) else {}
        analysis = report.get("analysis") if isinstance(report.get("analysis"), dict) else {}
        debug = report.get("debug") if isinstance(report.get("debug"), dict) else {}
        self.output.append(
            "\nRESULT\n"
            f"ok={report.get('ok')} status={report.get('status')} content_type={report.get('content_type')}\n"
            f"final_url={report.get('final_url')}\n"
            f"body_length={report.get('body_length')} text_length={report.get('text_length')}\n"
            f"description_count={analysis.get('description_count')} tags_count={analysis.get('tags_count')} json_ld_count={analysis.get('json_ld_count')}\n"
            f"title={metadata.get('title', '')}\n"
            f"item_id={metadata.get('item_id', '')}\n"
            f"description={metadata.get('description', '')}\n"
            f"error={report.get('error', '')}\n"
        )
        self.output.append(
            "DEBUG SNIPPETS\n"
            f"around_description_word={debug.get('around_description_word', '-')}\n"
            f"around_details_text={debug.get('around_details_text', '-')}\n"
            f"around_show_all_tags={debug.get('around_show_all_tags', '-')}\n"
        )

    def save_report(self) -> None:
        payload = {
            "saved_at": datetime.now().isoformat(timespec="seconds"),
            "detail_url": build_detail_url(self.input_edit.text()),
            "report": self.latest_report,
        }
        path = REPORT_DIR / f"envato_detail_true_fetch_{datetime.now():%Y%m%d_%H%M%S}.json"
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        self.output.append(f"\nSAVED: {path}")


def main() -> int:
    initial = " ".join(sys.argv[1:]).strip() or "80cd73bf-624e-4db5-b345-ec07ed1bb5c9"
    app = QApplication(sys.argv)
    window = DetailTrueFetchWindow(initial)
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
