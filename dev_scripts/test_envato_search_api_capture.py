"""Test nhanh việc bắt API search Envato để tìm metadata description/tags.

File này chỉ phục vụ thử nghiệm, không được import vào workflow chính.

Cách chạy:
    python dev_scripts/test_envato_search_api_capture.py "empty wallet"

Có thể truyền nguyên Envato search URL:
    python dev_scripts/test_envato_search_api_capture.py "https://app.envato.com/search?term=empty+wallet&itemType=stock-video"
"""

from __future__ import annotations

import json
import sys
from datetime import datetime
from pathlib import Path
from urllib.parse import quote_plus

from PySide6.QtCore import QTimer, QUrl
from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile, QWebEngineScript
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
REPORT_DIR = APP_ROOT / "output" / "api_capture"


CAPTURE_SCRIPT = r"""
(() => {
  if (window.__footageApiCaptureInstalled) return;
  window.__footageApiCaptureInstalled = true;
  window.__footageApiCaptures = [];

  const MAX_RECORDS = 120;
  const MAX_BODY_CHARS = 260000;
  const clean = (value) => String(value || "").replace(/\s+/g, " ").trim();
  const around = (text, term) => {
    const lower = text.toLowerCase();
    const idx = lower.indexOf(term.toLowerCase());
    if (idx < 0) return "";
    const start = Math.max(0, idx - 180);
    return clean(text.slice(start, start + 520));
  };
  const count = (text, pattern) => {
    try {
      return (text.match(new RegExp(pattern, "gi")) || []).length;
    } catch {
      return 0;
    }
  };
  const classify = (url, contentType, body) => {
    const lowerUrl = String(url || "").toLowerCase();
    const lowerBody = String(body || "").toLowerCase();
    const isJsonLike = String(contentType || "").toLowerCase().includes("json") || /^[\[{]/.test(String(body || "").trim());
    const itemSignals =
      count(body, "data-analytics-item_title") +
      count(body, "data-analytics-item_id") +
      count(body, "\"title\"") +
      count(body, "\"description\"") +
      count(body, "\"tags\"") +
      count(body, "stock-video");
    return {
      is_interesting:
        isJsonLike ||
        lowerUrl.includes("api") ||
        lowerUrl.includes("graphql") ||
        lowerUrl.includes("search") ||
        itemSignals > 0 ||
        lowerBody.includes("description") ||
        lowerBody.includes("tags"),
      is_json_like: isJsonLike,
      item_signals: itemSignals,
      description_count: count(body, "description"),
      tags_count: count(body, "\\btags?\\b"),
      item_title_attr_count: count(body, "data-analytics-item_title"),
      item_id_attr_count: count(body, "data-analytics-item_id"),
      stock_video_count: count(body, "stock-video"),
      snippet_description: around(body, "description"),
      snippet_tags: around(body, "tags"),
      snippet_item_title: around(body, "data-analytics-item_title") || around(body, "\"title\"")
    };
  };
  const pushRecord = (record) => {
    if (!record || !record.analysis?.is_interesting) return;
    window.__footageApiCaptures.push({
      captured_at: new Date().toISOString(),
      ...record
    });
    if (window.__footageApiCaptures.length > MAX_RECORDS) {
      window.__footageApiCaptures.splice(0, window.__footageApiCaptures.length - MAX_RECORDS);
    }
  };
  const recordBody = (kind, method, url, status, contentType, body) => {
    const text = String(body || "");
    pushRecord({
      kind,
      method: method || "GET",
      url: String(url || ""),
      status: Number(status || 0),
      content_type: String(contentType || ""),
      body_length: text.length,
      body_sample: clean(text.slice(0, 1600)),
      analysis: classify(url, contentType, text)
    });
  };

  const originalFetch = window.fetch;
  window.fetch = function(input, init) {
    const url = typeof input === "string" ? input : (input && input.url) || "";
    const method = (init && init.method) || (input && input.method) || "GET";
    return originalFetch.apply(this, arguments).then((response) => {
      try {
        const contentType = response.headers.get("content-type") || "";
        response.clone().text().then((body) => {
          recordBody("fetch", method, response.url || url, response.status, contentType, body.slice(0, MAX_BODY_CHARS));
        }).catch(() => {});
      } catch {}
      return response;
    });
  };

  const originalOpen = XMLHttpRequest.prototype.open;
  const originalSend = XMLHttpRequest.prototype.send;
  XMLHttpRequest.prototype.open = function(method, url) {
    this.__footageCaptureMethod = method;
    this.__footageCaptureUrl = url;
    return originalOpen.apply(this, arguments);
  };
  XMLHttpRequest.prototype.send = function() {
    this.addEventListener("loadend", () => {
      try {
        const contentType = this.getResponseHeader("content-type") || "";
        const body = typeof this.responseText === "string" ? this.responseText : "";
        recordBody(
          "xhr",
          this.__footageCaptureMethod,
          this.responseURL || this.__footageCaptureUrl,
          this.status,
          contentType,
          body.slice(0, MAX_BODY_CHARS)
        );
      } catch {}
    });
    return originalSend.apply(this, arguments);
  };

  window.__footageApiCaptureReport = () => JSON.stringify({
    page_url: location.href,
    records: window.__footageApiCaptures || [],
    resources: performance.getEntriesByType("resource")
      .map((entry) => ({
        name: entry.name,
        initiatorType: entry.initiatorType,
        transferSize: entry.transferSize || 0,
        encodedBodySize: entry.encodedBodySize || 0
      }))
      .filter((entry) => /api|graphql|search|json|stock-video|item/i.test(entry.name))
      .slice(-120)
  });
})();
"""


FETCH_RESOURCE_SCRIPT = r"""
(async () => {
  const urls = performance.getEntriesByType("resource")
    .map((entry) => entry.name)
    .filter((url) => /api|graphql|search|json|stock-video|item/i.test(url))
    .filter((url, index, list) => list.indexOf(url) === index)
    .slice(-40);

  const clean = (value) => String(value || "").replace(/\s+/g, " ").trim();
  const count = (text, pattern) => (String(text || "").match(new RegExp(pattern, "gi")) || []).length;
  const reports = [];
  for (const url of urls) {
    try {
      const response = await fetch(url, { credentials: "include" });
      const contentType = response.headers.get("content-type") || "";
      const body = await response.text();
      reports.push({
        url,
        status: response.status,
        content_type: contentType,
        body_length: body.length,
        description_count: count(body, "description"),
        tags_count: count(body, "\\btags?\\b"),
        item_title_attr_count: count(body, "data-analytics-item_title"),
        item_id_attr_count: count(body, "data-analytics-item_id"),
        stock_video_count: count(body, "stock-video"),
        sample: clean(body.slice(0, 1200))
      });
    } catch (error) {
      reports.push({ url, error: String(error && (error.message || error)) });
    }
  }
  return JSON.stringify(reports);
})();
"""


def build_search_url(value: str) -> str:
    """Nếu user nhập search term thì build URL search stock-video mặc định."""
    value = value.strip()
    if value.startswith("http://") or value.startswith("https://"):
      return value
    term = quote_plus(value or "empty wallet")
    return (
        "https://app.envato.com/search?"
        f"term={term}&itemType=stock-video&filter.categories=Stock+Footage&"
        "filter.video_resolutions=1080p+%28Full+HD%29"
    )


class EnvatoApiCaptureWindow(QWidget):
    """Cửa sổ test bắt request API Envato Search."""

    def __init__(self, initial_query: str) -> None:
        super().__init__()
        self.setWindowTitle("Envato Search API Capture Test")
        self.resize(1500, 920)
        self.latest_report: dict = {}
        self.latest_resource_fetch: list = []

        PROFILE_DIR.mkdir(parents=True, exist_ok=True)
        REPORT_DIR.mkdir(parents=True, exist_ok=True)

        self.profile = QWebEngineProfile("FootageFinderApiCaptureProfile", self)
        self.profile.setPersistentStoragePath(str(PROFILE_DIR))
        self.profile.setCachePath(str(PROFILE_DIR / "cache"))
        self.profile.setPersistentCookiesPolicy(QWebEngineProfile.ForcePersistentCookies)

        self.view = QWebEngineView()
        self.page = QWebEnginePage(self.profile, self.view)
        self.view.setPage(self.page)
        self.view.setZoomFactor(0.35)
        self._install_capture_script()

        self.url_edit = QLineEdit(build_search_url(initial_query))
        self.load_btn = QPushButton("Load / Reload")
        self.report_btn = QPushButton("Analyze Now")
        self.fetch_resources_btn = QPushButton("Fetch Resource URLs")
        self.save_btn = QPushButton("Save Report")
        self.output = QTextEdit()
        self.output.setReadOnly(True)

        top = QHBoxLayout()
        top.addWidget(QLabel("Search URL / Term"))
        top.addWidget(self.url_edit, 1)
        top.addWidget(self.load_btn)
        top.addWidget(self.report_btn)
        top.addWidget(self.fetch_resources_btn)
        top.addWidget(self.save_btn)

        layout = QVBoxLayout(self)
        layout.addLayout(top)
        layout.addWidget(self.view, 4)
        layout.addWidget(self.output, 2)

        self.load_btn.clicked.connect(self.load_current_url)
        self.report_btn.clicked.connect(self.analyze_now)
        self.fetch_resources_btn.clicked.connect(self.fetch_resource_urls)
        self.save_btn.clicked.connect(self.save_report)
        self.view.loadFinished.connect(self._on_load_finished)

        self.poll_timer = QTimer(self)
        self.poll_timer.setInterval(5000)
        self.poll_timer.timeout.connect(self.analyze_now)
        self.poll_timer.start()

        self.load_current_url()

    def _install_capture_script(self) -> None:
        script = QWebEngineScript()
        script.setName("FootageApiCapture")
        script.setInjectionPoint(QWebEngineScript.InjectionPoint.DocumentCreation)
        script.setWorldId(QWebEngineScript.ScriptWorldId.MainWorld)
        script.setRunsOnSubFrames(True)
        script.setSourceCode(CAPTURE_SCRIPT)
        self.profile.scripts().insert(script)

    def load_current_url(self) -> None:
        url = build_search_url(self.url_edit.text())
        self.url_edit.setText(url)
        self.output.append(f"\nLOAD: {url}")
        self.view.load(QUrl(url))

    def _on_load_finished(self, ok: bool) -> None:
        self.output.append(f"LOAD FINISHED: ok={ok}, url={self.view.url().toString()}")
        QTimer.singleShot(2500, self.analyze_now)

    def analyze_now(self) -> None:
        self.page.runJavaScript(
            "window.__footageApiCaptureReport ? window.__footageApiCaptureReport() : JSON.stringify({records: [], resources: []})",
            self._handle_report,
        )

    def _handle_report(self, raw: object) -> None:
        try:
            report = json.loads(raw if isinstance(raw, str) else "{}")
        except json.JSONDecodeError:
            report = {"records": [], "resources": [], "parse_error": str(raw)[:500]}
        self.latest_report = report
        records = report.get("records") if isinstance(report.get("records"), list) else []
        resources = report.get("resources") if isinstance(report.get("resources"), list) else []
        interesting = sorted(
            records,
            key=lambda item: (
                int(item.get("analysis", {}).get("description_count", 0))
                + int(item.get("analysis", {}).get("tags_count", 0))
                + int(item.get("analysis", {}).get("item_title_attr_count", 0))
                + int(item.get("analysis", {}).get("item_id_attr_count", 0))
            ),
            reverse=True,
        )[:10]

        self.output.append(
            f"\nCAPTURE REPORT: records={len(records)}, resource_urls={len(resources)}, page={report.get('page_url', '-')}"
        )
        for index, item in enumerate(interesting, start=1):
            analysis = item.get("analysis", {})
            self.output.append(
                f"{index}. {item.get('kind')} {item.get('status')} {item.get('content_type')} "
                f"desc={analysis.get('description_count')} tags={analysis.get('tags_count')} "
                f"title_attr={analysis.get('item_title_attr_count')} item_id={analysis.get('item_id_attr_count')}\n"
                f"   URL: {item.get('url')}\n"
                f"   snippet_description: {analysis.get('snippet_description') or '-'}\n"
                f"   snippet_tags: {analysis.get('snippet_tags') or '-'}"
            )

    def fetch_resource_urls(self) -> None:
        self.output.append("\nFETCH RESOURCE URLS: đang thử fetch lại resource/API URL cùng origin...")
        self.page.runJavaScript(FETCH_RESOURCE_SCRIPT, self._handle_resource_fetch)

    def _handle_resource_fetch(self, raw: object) -> None:
        try:
            data = json.loads(raw if isinstance(raw, str) else "[]")
        except json.JSONDecodeError:
            data = [{"parse_error": str(raw)[:500]}]
        self.latest_resource_fetch = data
        ranked = sorted(
            data,
            key=lambda item: (
                int(item.get("description_count", 0) or 0)
                + int(item.get("tags_count", 0) or 0)
                + int(item.get("item_title_attr_count", 0) or 0)
                + int(item.get("item_id_attr_count", 0) or 0)
            ),
            reverse=True,
        )[:12]
        self.output.append(f"RESOURCE FETCH REPORT: fetched={len(data)}")
        for index, item in enumerate(ranked, start=1):
            self.output.append(
                f"{index}. status={item.get('status')} desc={item.get('description_count')} "
                f"tags={item.get('tags_count')} title_attr={item.get('item_title_attr_count')} "
                f"item_id={item.get('item_id_attr_count')}\n"
                f"   URL: {item.get('url')}\n"
                f"   sample: {item.get('sample', '-')[:500]}"
            )

    def save_report(self) -> None:
        payload = {
            "saved_at": datetime.now().isoformat(timespec="seconds"),
            "search_url": self.url_edit.text(),
            "capture_report": self.latest_report,
            "resource_fetch_report": self.latest_resource_fetch,
        }
        path = REPORT_DIR / f"envato_api_capture_{datetime.now():%Y%m%d_%H%M%S}.json"
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        self.output.append(f"\nSAVED: {path}")


def main() -> int:
    query = " ".join(sys.argv[1:]).strip() or "empty wallet"
    app = QApplication(sys.argv)
    window = EnvatoApiCaptureWindow(query)
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
