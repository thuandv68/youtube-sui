"""Test fetch ngầm metadata detail Envato bằng browser profile đã login.

File này chỉ phục vụ thử nghiệm, không được import vào workflow chính.

Cách chạy:
    python dev_scripts/test_envato_detail_metadata_fetch.py 80cd73bf-624e-4db5-b345-ec07ed1bb5c9

Hoặc truyền nguyên detail URL:
    python dev_scripts/test_envato_detail_metadata_fetch.py "https://app.envato.com/search/stock-video/80cd73bf-624e-4db5-b345-ec07ed1bb5c9"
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
REPORT_DIR = APP_ROOT / "output" / "detail_metadata_fetch"


PARSE_CURRENT_DETAIL_DOM_SCRIPT = r"""
(() => {
  const clean = (value) => String(value || "").replace(/\s+/g, " ").trim();
  const decodeHtml = (value) => {
    const textarea = document.createElement("textarea");
    textarea.innerHTML = String(value || "");
    return textarea.value;
  };
  const stripTags = (html) => clean(decodeHtml(String(html || "")
    .replace(/<script[\s\S]*?<\/script>/gi, " ")
    .replace(/<style[\s\S]*?<\/style>/gi, " ")
    .replace(/<[^>]+>/g, " ")));
  const around = (text, term, before = 260, length = 900) => {
    const idx = String(text || "").toLowerCase().indexOf(String(term || "").toLowerCase());
    if (idx < 0) return "";
    const start = Math.max(0, idx - before);
    return clean(text.slice(start, start + length));
  };
  const firstMatch = (text, patterns) => {
    for (const pattern of patterns) {
      const match = text.match(pattern);
      if (match && match[1]) return clean(decodeHtml(match[1]));
    }
    return "";
  };
  const detailSegmentFromText = (text) => {
    const tagMarkerIndex = text.indexOf("Show all tags");
    const detailsIndex = text.indexOf("Details", tagMarkerIndex >= 0 ? tagMarkerIndex : 0);
    const similarIndex = text.indexOf("Similar by", detailsIndex >= 0 ? detailsIndex : 0);
    if (detailsIndex < 0) return text;
    return text.slice(detailsIndex, similarIndex >= 0 ? similarIndex : detailsIndex + 1600);
  };
  const parseDetailsFromText = (text) => {
    const segment = detailSegmentFromText(text);
    const labels = ["Length", "Resolution", "Frame Rate", "Alpha Channel", "Looped"];
    const details = {};
    for (let index = 0; index < labels.length; index += 1) {
      const label = labels[index];
      const nextLabel = labels[index + 1] || "";
      const start = segment.indexOf(label);
      if (start < 0) continue;
      const valueStart = start + label.length;
      const next = nextLabel ? segment.indexOf(nextLabel, valueStart) : -1;
      const rawValue = next >= 0 ? segment.slice(valueStart, next) : segment.slice(valueStart, valueStart + 80);
      details[label.toLowerCase().replace(/\s+/g, "_")] = clean(rawValue).slice(0, 120);
    }
    return details;
  };
  const parseTags = (text, title, author) => {
    const tags = [];
    const marker = "Show all tags";
    const details = "Details";
    const markerIndex = text.indexOf(marker);
    if (markerIndex >= 0) {
      const start = markerIndex + marker.length;
      const end = text.indexOf(details, start);
      const raw = end >= 0 ? text.slice(start, end) : text.slice(start, start + 350);
      raw.split(/\s+/)
        .map(clean)
        .filter(Boolean)
        .filter((tag) => tag.length <= 32)
        .forEach((tag) => tags.push(tag));
    } else if (title) {
      const titleIndex = text.indexOf(title);
      const detailsIndex = text.indexOf(details, Math.max(0, titleIndex));
      if (titleIndex >= 0 && detailsIndex > titleIndex) {
        const raw = text.slice(titleIndex + title.length, detailsIndex);
        raw.split(/\s+/)
          .map(clean)
          .filter(Boolean)
          .filter((tag) => tag.length <= 32)
          .filter((tag) => !["by", author, "Edit", "with", "AI", "Download", "Licenses", "Save"].includes(tag))
          .forEach((tag) => tags.push(tag));
      }
    }
    return Array.from(new Set(tags)).slice(0, 32);
  };
  const parseDescription = (text) => {
    const tail = detailSegmentFromText(text);
    const noDetails = tail
      .replace(/^Details\s*/i, "")
      .replace(/Length\s+[^.]{0,80}?Resolution\s+/i, "Resolution ")
      .replace(/Length\s+\d+\s+seconds\s+/i, "")
      .replace(/Resolution\s+\d+\s+x\s+\d+\s+/i, "")
      .replace(/Frame Rate\s+[\d.]+\s+fps\s+/i, "")
      .replace(/Alpha Channel\s+(Yes|No)\s+/i, "")
      .replace(/Looped\s+(Yes|No)\s+/i, "");
    const sentenceMatch = noDetails.match(/([A-Z][^.!?]{30,900}[.!?](?:\s+[A-Z][^.!?]{20,500}[.!?])?)/);
    return clean(sentenceMatch ? sentenceMatch[1] : noDetails).slice(0, 1100);
  };

  try {
    const html = document.documentElement.outerHTML || "";
    const text = stripTags(html);
    const title = firstMatch(html, [
      /data-cy="idp-title"[^>]*>([^<]+)</i,
      /data-analytics-item_title="([^"]+)"/i,
      /<title[^>]*>([^<]+)</i
    ]).replace(/\s*-\s*Envato\s*$/i, "");
    const author = firstMatch(html, [
      /data-cy="idp-author-link"[^>]*>([^<]+)</i,
      /data-analytics-item_author="([^"]+)"/i
    ]).replace(/^by\s+/i, "");
    const itemId = location.pathname.split("/").filter(Boolean).pop() || firstMatch(html, [
      /data-analytics-item_id="([^"]+)"/i,
      /"itemUuid","([^"]+)"/i
    ]);
    const details = parseDetailsFromText(text);
    const tags = parseTags(text, title, author);
    const description = parseDescription(text);

    return JSON.stringify({
      ok: true,
      status: 200,
      final_url: location.href,
      content_type: "text/html; source=loaded-dom",
      html_length: html.length,
      text_length: text.length,
      metadata: {
        item_id: itemId,
        title,
        author,
        tags,
        description,
        details
      },
      debug: {
        around_title: title ? around(text, title) : "",
        around_tags: around(text, "Show all tags"),
        detail_segment: detailSegmentFromText(text),
        around_details: around(detailSegmentFromText(text), "Details", 0, 900),
        around_description_word: around(text, "Description"),
        html_sample: html.slice(0, 1200),
        text_sample: text.slice(0, 1800)
      }
    });
  } catch (error) {
    return JSON.stringify({
      ok: false,
      error: String(error && (error.stack || error.message || error)),
      detail_url: location.href
    });
  }
})();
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


class DetailMetadataFetchWindow(QWidget):
    """Cửa sổ test fetch ngầm detail metadata."""

    def __init__(self, initial_value: str) -> None:
        super().__init__()
        self.setWindowTitle("Test lấy metadata trang detail Envato")
        self.resize(1300, 860)
        self.latest_report: dict = {}

        PROFILE_DIR.mkdir(parents=True, exist_ok=True)
        REPORT_DIR.mkdir(parents=True, exist_ok=True)

        self.profile = QWebEngineProfile("FootageFinderDetailMetadataProfile", self)
        self.profile.setPersistentStoragePath(str(PROFILE_DIR))
        self.profile.setCachePath(str(PROFILE_DIR / "cache"))
        self.profile.setPersistentCookiesPolicy(QWebEngineProfile.ForcePersistentCookies)

        self.view = QWebEngineView()
        self.page = QWebEnginePage(self.profile, self.view)
        self.view.setPage(self.page)
        self.view.setZoomFactor(0.45)

        self.input_edit = QLineEdit(build_detail_url(initial_value))
        self.open_btn = QPushButton("Mở trang detail")
        self.fetch_btn = QPushButton("Lấy metadata")
        self.save_btn = QPushButton("Lưu báo cáo")
        self.output = QTextEdit()
        self.output.setReadOnly(True)

        top = QHBoxLayout()
        top.addWidget(QLabel("URL detail / Item ID"))
        top.addWidget(self.input_edit, 1)
        top.addWidget(self.open_btn)
        top.addWidget(self.fetch_btn)
        top.addWidget(self.save_btn)

        layout = QVBoxLayout(self)
        layout.addLayout(top)
        layout.addWidget(self.view, 3)
        layout.addWidget(self.output, 2)

        self.open_btn.clicked.connect(self.open_detail)
        self.fetch_btn.clicked.connect(self.fetch_metadata)
        self.save_btn.clicked.connect(self.save_report)
        self.view.loadFinished.connect(self._on_load_finished)

        self.open_detail()

    def open_detail(self) -> None:
        url = build_detail_url(self.input_edit.text())
        self.input_edit.setText(url)
        self.output.append(f"\nMỞ: {url}")
        self.view.load(QUrl(url))

    def _on_load_finished(self, ok: bool) -> None:
        self.output.append(f"TẢI XONG: ok={ok}, url={self.view.url().toString()}")
        QTimer.singleShot(1800, self.fetch_metadata)

    def fetch_metadata(self) -> None:
        url = build_detail_url(self.input_edit.text())
        self.input_edit.setText(url)
        current_url = self.view.url().toString()
        if current_url != url:
            self.output.append(f"\nURL hiện tại khác input, đang load lại detail trước khi parse: {url}")
            self.view.load(QUrl(url))
            return
        self.output.append(f"\nPARSE DOM TRANG DETAIL ĐÃ TẢI: {url}")
        self.page.runJavaScript(PARSE_CURRENT_DETAIL_DOM_SCRIPT, self._handle_report)

    def _handle_report(self, raw: object) -> None:
        try:
            report = json.loads(raw if isinstance(raw, str) else "{}")
        except json.JSONDecodeError:
            report = {"ok": False, "parse_error": str(raw)[:1000]}
        self.latest_report = report
        metadata = report.get("metadata") if isinstance(report.get("metadata"), dict) else {}
        details = metadata.get("details") if isinstance(metadata.get("details"), dict) else {}
        self.output.append(
            "\nRESULT\n"
            f"ok={report.get('ok')} status={report.get('status')} html_length={report.get('html_length')} text_length={report.get('text_length')}\n"
            f"title={metadata.get('title', '')}\n"
            f"author={metadata.get('author', '')}\n"
            f"item_id={metadata.get('item_id', '')}\n"
            f"tags={', '.join(metadata.get('tags') or [])}\n"
            f"length={details.get('length', '')} | resolution={details.get('resolution', '')} | frame_rate={details.get('frame_rate', '')}\n"
            f"description={metadata.get('description', '')}\n"
        )
        debug = report.get("debug") if isinstance(report.get("debug"), dict) else {}
        self.output.append(
            "DEBUG SNIPPETS\n"
            f"around_tags={debug.get('around_tags', '-')}\n"
            f"around_details={debug.get('around_details', '-')}\n"
        )

    def save_report(self) -> None:
        payload = {
            "saved_at": datetime.now().isoformat(timespec="seconds"),
            "detail_url": build_detail_url(self.input_edit.text()),
            "report": self.latest_report,
        }
        path = REPORT_DIR / f"envato_detail_metadata_{datetime.now():%Y%m%d_%H%M%S}.json"
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        self.output.append(f"\nĐÃ LƯU: {path}")


def main() -> int:
    initial = " ".join(sys.argv[1:]).strip() or "80cd73bf-624e-4db5-b345-ec07ed1bb5c9"
    app = QApplication(sys.argv)
    window = DetailMetadataFetchWindow(initial)
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
