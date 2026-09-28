"""JavaScript extract kết quả từ trang Envato."""

from __future__ import annotations


FIRST_RESULT_SCRIPT = r"""
(() => {
  const EXTRACT_RESULT_LIMIT = 80;
  const clean = (value) => (value || "").replace(/\s+/g, " ").trim();

  const absoluteUrl = (value) => {
    try {
      if (!value) return "";
      return new URL(value, window.location.href).toString();
    } catch {
      return "";
    }
  };

  const decodeHtml = (value) => {
    const textarea = document.createElement("textarea");
    textarea.innerHTML = value || "";
    return textarea.value;
  };

  const parseAttr = (htmlText, attrName) => {
    const pattern = new RegExp(attrName + '="([^"]*)"', "i");
    const match = htmlText.match(pattern);
    return match ? decodeHtml(match[1]) : "";
  };

  const firstAttr = (htmlText, attrNames) => {
    for (const attrName of attrNames) {
      const value = parseAttr(htmlText, attrName);
      if (value) return value;
    }
    return "";
  };

  const firstSrcFromSrcset = (srcset) => {
    const first = clean(srcset).split(",")[0] || "";
    return first.split(/\s+/)[0] || "";
  };

  const srcsetItems = (srcset) =>
    clean(srcset)
      .split(",")
      .map((item) => {
        const parts = clean(item).split(/\s+/);
        const url = absoluteUrl(parts[0] || "");
        const width = Number.parseInt((parts[1] || "").replace(/[^\d]/g, ""), 10) || 0;
        return { url, width };
      })
      .filter((item) => item.url);

  const bestSrcFromSrcset = (srcset) => {
    const items = srcsetItems(srcset);
    if (items.length === 0) return "";

    const score = (item) => {
      const targetWidth = 300;
      const widthPenalty = item.width ? Math.abs(item.width - targetWidth) : 1000;
      const jpegBonus = /[?&]format=jpeg\b/i.test(item.url) || /\.jpe?g(?:[?#]|$)/i.test(item.url) ? -10000 : 0;
      return jpegBonus + widthPenalty;
    };

    return items.sort((a, b) => score(a) - score(b))[0]?.url || "";
  };

  const imageUrlFromImg = (img) => {
    if (!img) return "";
    return (
      bestSrcFromSrcset(img.getAttribute?.("srcset") || "") ||
      absoluteUrl(img.getAttribute?.("src") || "") ||
      absoluteUrl(img.currentSrc || "") ||
      absoluteUrl(img.src || "")
    );
  };

  const compactCardText = (card) => {
    let node = card;
    let best = "";
    for (let depth = 0; node && depth < 7; depth += 1) {
      const text = clean(node.innerText);
      if (text.length > best.length) best = text;
      node = node.parentElement;
    }
    return best;
  };

  const normalizedResultIndex = (value) => {
    const parsed = Number.parseInt(clean(value) || "999999", 10);
    return Number.isFinite(parsed) ? parsed : 999999;
  };

  const expectedItemType = () => {
    const params = new URLSearchParams(window.location.search || "");
    const itemType = clean(params.get("itemType")).toLowerCase();
    if (itemType === "photos" || itemType === "stock-video") return itemType;
    return "";
  };

  const isSupportedItemType = (value) => {
    const itemType = clean(value).toLowerCase();
    const expected = expectedItemType();
    if (expected) return itemType === expected;
    return itemType === "stock-video" || itemType === "photos";
  };

  const resultFromCardAnchor = (anchor) => {
    const card = anchor.closest("[data-cy='item-card']") || anchor;
    const img = card.querySelector("img") || anchor.querySelector("img");
    const video = card.querySelector("video") || anchor.querySelector("video");
    const text = compactCardText(card);
    const title =
      clean(anchor.getAttribute("data-analytics-item_title")) ||
      clean(anchor.getAttribute("aria-label")) ||
      clean(anchor.getAttribute("title"));

    return {
      title: title || "Envato stock result",
      item_url: absoluteUrl(anchor.getAttribute("href") || anchor.href || ""),
      thumbnail_url: imageUrlFromImg(img),
      preview_video_url:
        video?.currentSrc ||
        video?.src ||
        absoluteUrl(video?.getAttribute?.("src")) ||
        "",
      duration: (text.match(/\b\d{1,2}:\d{2}\b/) || [""])[0],
      raw_text: text.slice(0, 1000),
      debug: {
        source: "envato_card_selector",
        item_id: clean(anchor.getAttribute("data-analytics-item_id")),
        item_type: clean(anchor.getAttribute("data-analytics-item_type")),
        author: clean(anchor.getAttribute("data-analytics-item_author")),
        result_index: normalizedResultIndex(anchor.getAttribute("data-analytics-result_index")),
        page_url: window.location.href
      }
    };
  };

  const resultFromHtmlAnchor = (html, match) => {
    const tag = match[0];
    const title = clean(parseAttr(tag, "data-analytics-item_title"));
    const href = absoluteUrl(parseAttr(tag, "href"));
    if (!href || !title) return null;

    const chunk = html.slice(match.index, Math.min(html.length, match.index + 12000));
    const imgTag = chunk.match(/<img\b[^>]*(?:src|srcset)="[^"]+"[^>]*>/i)?.[0] || "";
    const videoTag = chunk.match(/<video\b[^>]*src="[^"]+"[^>]*>/i)?.[0] || "";
    const textChunk = clean(decodeHtml(chunk.replace(/<[^>]+>/g, " ")));

    return {
      title,
      item_url: href,
      thumbnail_url:
        bestSrcFromSrcset(parseAttr(imgTag, "srcset")) ||
        absoluteUrl(firstSrcFromSrcset(firstAttr(imgTag, ["srcset", "src"]))),
      preview_video_url: absoluteUrl(firstAttr(videoTag, ["src"])),
      duration: (textChunk.match(/\b\d{1,2}:\d{2}\b/) || [""])[0],
      raw_text: textChunk.slice(0, 1000),
      debug: {
        source: "envato_html_fallback",
        item_id: clean(parseAttr(tag, "data-analytics-item_id")),
        item_type: clean(parseAttr(tag, "data-analytics-item_type")),
        author: clean(parseAttr(tag, "data-analytics-item_author")),
        result_index: normalizedResultIndex(parseAttr(tag, "data-analytics-result_index")),
        page_url: window.location.href
      }
    };
  };

  const uniqueSorted = (items) => {
    const seen = new Set();
    return items
      .filter((item) => item && item.item_url && item.title)
      .sort((a, b) => a.debug.result_index - b.debug.result_index)
      .filter((item) => {
        const key = item.debug.item_id || item.item_url;
        if (seen.has(key)) return false;
        seen.add(key);
        return true;
      })
      .slice(0, EXTRACT_RESULT_LIMIT);
  };

  const cardAnchors = Array.from(
    document.querySelectorAll(
      '[data-cy="item-card"] a[data-analytics-name="select_item"][data-analytics-item_type], a[data-analytics-name="select_item"][data-analytics-item_type]'
    )
  ).filter((anchor) => isSupportedItemType(anchor.getAttribute("data-analytics-item_type")));

  const domResults = uniqueSorted(cardAnchors.map(resultFromCardAnchor));
  if (domResults.length > 0) return domResults;

  const html = document.documentElement.innerHTML || "";
  const htmlMatches = Array.from(html.matchAll(/<a\b[^>]*>/gi)).filter((match) =>
    parseAttr(match[0], "data-analytics-name") === "select_item" &&
    isSupportedItemType(parseAttr(match[0], "data-analytics-item_type"))
  );

  return uniqueSorted(htmlMatches.map((match) => resultFromHtmlAnchor(html, match)));
})();
"""


_FIRST_RESULT_EXPRESSION = FIRST_RESULT_SCRIPT.strip()
if _FIRST_RESULT_EXPRESSION.endswith(";"):
    _FIRST_RESULT_EXPRESSION = _FIRST_RESULT_EXPRESSION[:-1]


EXTRACT_WITH_DEBUG_SCRIPT = (
    r"""
(() => {
  const debugCounts = () => ({
    item_card: document.querySelectorAll('[data-cy="item-card"]').length,
    select_item: document.querySelectorAll('a[data-analytics-name="select_item"]').length,
    stock_video_select_item: document.querySelectorAll('a[data-analytics-name="select_item"][data-analytics-item_type="stock-video"]').length,
    photo_select_item: document.querySelectorAll('a[data-analytics-name="select_item"][data-analytics-item_type="photos"]').length,
    analytics_title: document.querySelectorAll('[data-analytics-item_title]').length,
    data_item_uuid: document.querySelectorAll('[data-item-uuid]').length,
    item_action_download: document.querySelectorAll('[data-cy="item-action-download"]').length,
    img: document.querySelectorAll('img').length,
    video: document.querySelectorAll('video').length,
    body_text_length: (document.body?.innerText || "").length,
    ready_state: document.readyState,
    url: window.location.href
  });

  try {
    const results = (
"""
    + _FIRST_RESULT_EXPRESSION
    + r"""
    );
    return JSON.stringify({
      ok: Array.isArray(results),
      results: Array.isArray(results) ? results : [],
      debug: debugCounts(),
      error: Array.isArray(results) ? "" : "Extractor không trả về list."
    });
  } catch (error) {
    return JSON.stringify({
      ok: false,
      results: [],
      debug: debugCounts(),
      error: String(error && (error.stack || error.message || error))
    });
  }
})();
"""
)


SCROLL_RESULTS_SCRIPT = r"""
(() => {
  const visible = (el) => {
    if (!el) return false;
    const rect = el.getBoundingClientRect();
    const style = window.getComputedStyle(el);
    return rect.width > 1 && rect.height > 1 && style.display !== "none" && style.visibility !== "hidden";
  };

  const scrollables = Array.from(document.querySelectorAll("main, section, div, body, html"))
    .filter((el) => visible(el))
    .filter((el) => el.scrollHeight > el.clientHeight + 120)
    .map((el) => {
      const rect = el.getBoundingClientRect();
      return {
        el,
        score: (rect.width * rect.height) + Math.max(0, rect.left - 200) * 1000 + (el.scrollHeight - el.clientHeight),
        before: el.scrollTop,
        max: el.scrollHeight - el.clientHeight
      };
    })
    .sort((a, b) => b.score - a.score);

  const target = scrollables[0]?.el || document.scrollingElement || document.documentElement;
  const before = target.scrollTop || window.scrollY || 0;
  const step = Math.max(420, Math.floor(window.innerHeight * 0.82));

  if (target === document.scrollingElement || target === document.documentElement || target === document.body) {
    window.scrollBy(0, step);
  } else {
    target.scrollBy(0, step);
  }

  const after = target.scrollTop || window.scrollY || 0;
  return JSON.stringify({
    before,
    after,
    moved: Math.abs(after - before),
    step,
    scrollable_count: scrollables.length,
    target_tag: target.tagName || "window"
  });
})();
"""
