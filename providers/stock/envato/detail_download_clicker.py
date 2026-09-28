"""JavaScript click download trên trang detail Envato."""

from __future__ import annotations


def build_detail_download_script(max_video_size_mb: float | None = None) -> str:
    """Tạo script click download trên trang detail Envato."""
    max_size = float(max_video_size_mb or 0)
    return DETAIL_DOWNLOAD_SCRIPT.replace("__MAX_VIDEO_SIZE_MB__", f"{max_size:.3f}")


DETAIL_DOWNLOAD_SCRIPT = r"""
(() => {
  const PREFERRED_RESOLUTION = "1080P";
  const MAX_VIDEO_SIZE_MB = __MAX_VIDEO_SIZE_MB__;
  const clean = (value) => (value || "").replace(/\s+/g, " ").trim();

  const visible = (el) => {
    if (!el) return false;
    const rect = el.getBoundingClientRect();
    const style = window.getComputedStyle(el);
    return rect.width > 0 && rect.height > 0 && style.visibility !== "hidden" && style.display !== "none";
  };

  const textOf = (el) => clean(
    `${el?.innerText || ""} ${el?.getAttribute?.("aria-label") || ""} ${el?.getAttribute?.("title") || ""}`
  );

  const firstMatch = (text, patterns) => {
    for (const pattern of patterns) {
      const match = text.match(pattern);
      if (match && match[1]) return clean(match[1]);
    }
    return "";
  };

  const parseDurationSeconds = (value) => {
    const text = clean(value).toLowerCase();
    const minuteSecond = text.match(/(\d+)\s*min(?:ute)?s?\s*(\d+)?\s*sec/);
    if (minuteSecond) return Number(minuteSecond[1]) * 60 + Number(minuteSecond[2] || 0);
    const seconds = text.match(/(\d+(?:\.\d+)?)\s*sec/);
    if (seconds) return Number(seconds[1]);
    const clock = text.match(/^(\d+):(\d{2})$/);
    if (clock) return Number(clock[1]) * 60 + Number(clock[2]);
    return null;
  };

  const detailMetadata = () => {
    const bodyText = clean(document.body?.innerText || "");
    const isPhoto = /\/photos\//.test(window.location.pathname);
    const lengthText = firstMatch(bodyText, [
      /Length\s+([^]+?)\s+Resolution\s+/i,
      /Length\s+(\d+(?:\.\d+)?\s*seconds?)/i,
      /Length\s+(\d+:\d{2})/i
    ]);
    // data-cy="idp-description" chứa đúng nội dung mô tả (giống cách title dùng
    // data-cy="idp-title") - ổn định hơn nhiều so với regex dò giữa 2 cụm từ mốc
    // trên toàn bộ innerText, vốn dễ bắt nhầm khi trang có thêm phần tử chen vào.
    const description = clean(document.querySelector('[data-cy="idp-description"]')?.textContent);
    return {
      title: clean(document.querySelector('[data-cy="idp-title"]')?.textContent)
        || clean(document.querySelector("h1")?.textContent),
      description,
      duration_seconds: isPhoto ? null : parseDurationSeconds(lengthText)
    };
  };

  const formatTextOf = (el) => clean(
    `${el?.getAttribute?.("data-analytics-format_label") || ""} ${textOf(el)}`
  );

  const isPreferredFormat = (text) =>
    /\b1080p\b/i.test(text) || /1920\s*x\s*1080/i.test(text) || /full hd/i.test(text);

  const parseFileSizeMb = (text) => {
    const matches = Array.from(clean(text).matchAll(/([\d.,]+)\s*(KB|MB|GB)\b/gi));
    if (!matches.length) return 0;
    const match = matches[matches.length - 1];
    const value = Number(String(match[1]).replace(/,/g, ""));
    if (!Number.isFinite(value) || value <= 0) return 0;
    const unit = String(match[2] || "").toUpperCase();
    if (unit === "GB") return value * 1024;
    if (unit === "KB") return value / 1024;
    return value;
  };

  const sizeRejectPayload = (formatText, extra = {}) => {
    const sizeMb = parseFileSizeMb(formatText);
    if (MAX_VIDEO_SIZE_MB > 0 && sizeMb > MAX_VIDEO_SIZE_MB) {
      return {
        ok: false,
        clicked: false,
        rejected_by_size: true,
        reason: "video_file_too_large",
        file_size_mb: sizeMb,
        max_size_mb: MAX_VIDEO_SIZE_MB,
        selected_format: formatText,
        ...extra
      };
    }
    return null;
  };

  const click = (el) => {
    if (!el || !visible(el)) return false;
    const target = el.closest?.("button, a[href], [role='button'], [role='option'], [role='menuitem'], label") || el;
    target.scrollIntoView?.({ block: "center", inline: "center" });
    target.dispatchEvent(new MouseEvent("mouseover", { bubbles: true, cancelable: true, view: window }));
    target.dispatchEvent(new MouseEvent("mousemove", { bubbles: true, cancelable: true, view: window }));
    target.click();
    return true;
  };

  const downloadButton = () =>
    document.querySelector('[data-cy="idp-download-button"]') ||
    document.querySelector('button[data-analytics-context="item-details"][data-analytics-name="download"][data-analytics-item_type]');

  const formatTrigger = () => document.querySelector('[data-cy="idp-format-dropdown-trigger"]');

  const formatOptions = () => {
    const explicitOptions = Array.from(document.querySelectorAll('[data-cy="idp-format-option"]'));
    if (explicitOptions.length) return explicitOptions;

    const openMenus = Array.from(
      document.querySelectorAll('[role="dialog"], [role="menu"], [role="listbox"], [data-floating-ui-focusable], [data-popper-placement], [popover]')
    ).filter(visible);
    return openMenus.flatMap((root) =>
      Array.from(root.querySelectorAll("button, a[href], [role='button'], [role='option'], [role='menuitem']"))
    );
  };

  const preferredFormatOption = () =>
    formatOptions().find((option) => visible(option) && isPreferredFormat(formatTextOf(option))) || null;

  const pageDebug = () => ({
    idp_download_button_count: document.querySelectorAll('[data-cy="idp-download-button"]').length,
    item_details_download_count: document.querySelectorAll('button[data-analytics-context="item-details"][data-analytics-name="download"][data-analytics-item_type]').length,
    item_details_photo_download_count: document.querySelectorAll('button[data-analytics-context="item-details"][data-analytics-name="download"][data-analytics-item_type="photos"]').length,
    item_details_video_download_count: document.querySelectorAll('button[data-analytics-context="item-details"][data-analytics-name="download"][data-analytics-item_type="stock-video"]').length,
    format_trigger_count: document.querySelectorAll('[data-cy="idp-format-dropdown-trigger"]').length,
    format_option_count: document.querySelectorAll('[data-cy="idp-format-option"]').length,
    item_action_download_count: document.querySelectorAll('[data-cy="item-action-download"]').length
  });

  const result = (payload) => JSON.stringify({
    preferred_resolution: PREFERRED_RESOLUTION,
    url: window.location.href,
    detail_metadata: detailMetadata(),
    debug: pageDebug(),
    ...payload
  });

  const button = downloadButton();
  if (!button) {
    return result({
      ok: false,
      clicked: false,
      reason: "detail_download_button_not_found"
    });
  }

  const activeItemType = clean(button.getAttribute("data-analytics-item_type")).toLowerCase();
  const trigger = formatTrigger();
  const primaryFormat = formatTextOf(button);

  if (activeItemType !== "stock-video" || !trigger) {
    if (activeItemType === "stock-video") {
      const reject = sizeRejectPayload(primaryFormat, {
        mode: "detail_download_single_format",
        item_type: activeItemType,
        button_text: textOf(button)
      });
      if (reject) return result(reject);
    }
    const clicked = click(button);
    return result({
      ok: clicked,
      clicked,
      reason: clicked ? "" : "detail_download_button_not_visible",
      mode: "detail_download_single_format",
      item_type: activeItemType,
      file_size_mb: activeItemType === "stock-video" ? parseFileSizeMb(primaryFormat) : 0,
      selected_format: primaryFormat,
      button_text: textOf(button)
    });
  }

  if (isPreferredFormat(primaryFormat)) {
    const reject = sizeRejectPayload(primaryFormat, {
      mode: "detail_download_primary_1080",
      button_text: textOf(button)
    });
    if (reject) return result(reject);
    const clicked = click(button);
    return result({
      ok: clicked,
      clicked,
      reason: clicked ? "" : "detail_download_button_not_visible",
      mode: "detail_download_primary_1080",
      file_size_mb: parseFileSizeMb(primaryFormat),
      selected_format: primaryFormat,
      button_text: textOf(button)
    });
  }

  const option = preferredFormatOption();
  if (option) {
    const optionFormat = formatTextOf(option);
    const reject = sizeRejectPayload(optionFormat, {
      mode: "detail_download_format_option_1080",
      current_format: primaryFormat,
      button_text: textOf(button)
    });
    if (reject) return result(reject);
    const clicked = click(option);
    return result({
      ok: clicked,
      clicked,
      reason: clicked ? "" : "detail_1080_option_not_visible",
      mode: "detail_download_format_option_1080",
      current_format: primaryFormat,
      file_size_mb: parseFileSizeMb(optionFormat),
      selected_format: optionFormat,
      button_text: textOf(button)
    });
  }

  const opened = click(trigger);
  return result({
    ok: opened,
    clicked: false,
    reason: opened ? "waiting_for_1080_format_option" : "detail_format_trigger_not_visible",
    mode: "detail_open_format_menu",
    current_format: primaryFormat,
    selected_format: "",
    button_text: textOf(button),
    pending_action: "select_1080_format"
  });
})();
"""
