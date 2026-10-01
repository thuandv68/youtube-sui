"""AI scorer và rule-based scorer cho việc chọn stock."""

from __future__ import annotations

import re
import time
from typing import Any

from PySide6.QtCore import QThread, Signal

from features.footage.ai.codex_cli_client import CodexCliClient
from features.footage.ai.types import AIEngineError
from features.footage.ai.openai_client import OpenAIClient
from features.footage.ai.prompts import (
    AI_SCORING_SYSTEM_PROMPT,
    build_ai_repair_messages,
    build_ai_scoring_messages,
    build_ai_scoring_multimodal_content,
    render_messages_as_text,
)
from features.footage.ai.thumbnail_payload import prepare_candidate_thumbnail_inputs
from features.footage.ai.response_parser import AIResponseParseError, parse_selected_candidate_id
from features.footage.domain.models import SelectionResult, StockCandidate, SearchInputRow


AI_REPAIR_RETRY_COUNT = 1

class AISelectionWorker(QThread):
    """Worker gọi AI engine (OpenAI API hoặc Codex CLI) trên thread riêng để UI không bị đứng."""

    selection_succeeded = Signal(object)
    selection_failed = Signal(str)

    def __init__(
        self,
        row: SearchInputRow,
        candidates: list[StockCandidate],
        model: str,
        engine: str = "api",
        api_key: str = "",
        reasoning_effort: str = "",
        codex_session_id: str = "",
        retry_attempts: int = 0,
        thumbnail_scoring_enabled: bool = False,
    ) -> None:
        super().__init__()
        self.row = row
        self.candidates = list(candidates)
        self.model = model
        self.engine = engine
        self.api_key = api_key
        self.reasoning_effort = reasoning_effort
        self.codex_session_id = codex_session_id
        self.retry_attempts = max(0, min(3, int(retry_attempts)))
        self.thumbnail_scoring_enabled = bool(thumbnail_scoring_enabled)

    def run(self) -> None:
        try:
            if self.isInterruptionRequested():
                return
            if self.engine == "codex_cli":
                result = select_candidate_with_codex_cli(
                    self.row,
                    self.candidates,
                    self.model,
                    self.reasoning_effort,
                    session_id=self.codex_session_id,
                    retry_attempts=self.retry_attempts,
                )
            else:
                result = select_candidate_with_openai(
                    self.row,
                    self.candidates,
                    self.api_key,
                    self.model,
                    retry_attempts=self.retry_attempts,
                    thumbnail_scoring_enabled=self.thumbnail_scoring_enabled,
                )
        except Exception as exc:
            if self.isInterruptionRequested():
                return
            self.selection_failed.emit(str(exc))
            return
        if self.isInterruptionRequested():
            return
        self.selection_succeeded.emit(result)


def select_candidate_with_openai(
    row: SearchInputRow,
    candidates: list[StockCandidate],
    api_key: str,
    model: str,
    retry_attempts: int = 0,
    thumbnail_scoring_enabled: bool = False,
) -> SelectionResult:
    """Gọi OpenAI để chọn đúng một candidate của row."""
    client = OpenAIClient(api_key=api_key)
    thumbnails = prepare_candidate_thumbnail_inputs(candidates) if thumbnail_scoring_enabled else []
    multimodal_disabled = False

    def score_call() -> Any:
        nonlocal multimodal_disabled
        if thumbnails and not multimodal_disabled:
            try:
                return client.create_content_response(
                    model=model,
                    instructions=AI_SCORING_SYSTEM_PROMPT,
                    content=build_ai_scoring_multimodal_content(row, candidates, thumbnails),
                )
            except AIEngineError:
                # Một số model/tài khoản đã cấu hình có thể không nhận input ảnh. Lần thử lại chỉ gửi text.
                multimodal_disabled = True
                return client.create_text_response(model=model, messages=build_ai_scoring_messages(row, candidates))
        return client.create_text_response(model=model, messages=build_ai_scoring_messages(row, candidates))

    def repair_call(raw_output: str, valid_ids: set[str]) -> Any:
        return client.create_text_response(
            model=model,
            messages=build_ai_repair_messages(raw_output, sorted(valid_ids)),
        )

    return _select_candidate_via_ai(row, candidates, score_call, repair_call, retry_attempts)


def select_candidate_with_codex_cli(
    row: SearchInputRow,
    candidates: list[StockCandidate],
    model: str,
    reasoning_effort: str,
    session_id: str = "",
    retry_attempts: int = 0,
) -> SelectionResult:
    """Gọi Codex CLI (phiên đăng nhập ChatGPT có sẵn) để chọn đúng một candidate của row.

    Nếu `session_id` rỗng, Codex CLI tạo phiên mới; id thực tế được resolve sau lần gọi đầu
    và dùng lại (resume) cho các lần gọi tiếp theo trong cùng lần chấm điểm (kể cả repair).
    """
    client = CodexCliClient()
    session_state = {"id": session_id}

    def _call(prompt: str) -> Any:
        result = client.create_text_response(
            prompt=prompt,
            model=model,
            reasoning_effort=reasoning_effort,
            session_id=session_state["id"],
        )
        session_state["id"] = result.session_id or session_state["id"]
        return result

    def score_call() -> Any:
        return _call(render_messages_as_text(build_ai_scoring_messages(row, candidates)))

    def repair_call(raw_output: str, valid_ids: set[str]) -> Any:
        return _call(render_messages_as_text(build_ai_repair_messages(raw_output, sorted(valid_ids))))

    selection = _select_candidate_via_ai(row, candidates, score_call, repair_call, retry_attempts)
    selection.session_id = session_state["id"]
    return selection


def _select_candidate_via_ai(
    row: SearchInputRow,
    candidates: list[StockCandidate],
    score_call: Any,
    repair_call: Any,
    retry_attempts: int = 0,
) -> SelectionResult:
    if not candidates:
        raise ValueError("Không có candidate để AI scoring.")

    valid_ids = {candidate.candidate_id for candidate in candidates}
    candidate_by_id = {candidate.candidate_id: candidate for candidate in candidates}

    result = _call_ai_with_retry(score_call, context=f"{row.beat_id}: chấm điểm AI", retry_attempts=retry_attempts)

    repaired = False
    raw_output = str(result.text or "").strip()
    try:
        selected_id = parse_selected_candidate_id(raw_output, valid_ids)
    except AIResponseParseError as parse_error:
        try:
            selected_id, repair_output = _repair_invalid_ai_output(
                repair_call,
                raw_output,
                valid_ids,
                retry_attempts,
            )
            repaired = True
        except AIResponseParseError as repair_error:
            ids_preview = _preview_ids(valid_ids)
            raise AIResponseParseError(
                f"{row.beat_id}: AI không map được candidate_id. "
                f"valid_count={len(valid_ids)}, valid_ids={ids_preview}, "
                f"raw_output={_preview_text(raw_output)}. "
                f"parse_error={parse_error}; repair_error={repair_error}"
            ) from repair_error
    else:
        repair_output = ""

    return SelectionResult(
        candidate=candidate_by_id[selected_id],
        method="AI",
        message=f"AI chọn {selected_id}",
        usage=result.usage,
        debug={
            "selected_id": selected_id,
            "candidate_count": len(candidates),
            "valid_ids_preview": _preview_ids(valid_ids),
            "raw_output_preview": _preview_text(raw_output),
            "repair_used": repaired,
            "repair_output_preview": _preview_text(repair_output),
        },
    )



def _call_ai_with_retry(call: Any, context: str, retry_attempts: int = 0) -> Any:
    last_error: Exception | None = None
    retry_count = max(0, min(3, int(retry_attempts)))
    for attempt in range(retry_count + 1):
        try:
            return call()
        except AIEngineError as exc:
            last_error = exc
            if attempt >= retry_count:
                break
            time.sleep(0.8 * (attempt + 1))
    raise AIEngineError(f"{context} lỗi sau {retry_count + 1} lần gọi API: {last_error}")


def _repair_invalid_ai_output(
    repair_call: Any,
    raw_output: str,
    valid_ids: set[str],
    retry_attempts: int = 0,
) -> tuple[str, str]:
    last_error = ""
    for _ in range(AI_REPAIR_RETRY_COUNT):
        result = _call_ai_with_retry(
            lambda: repair_call(raw_output, valid_ids),
            context="AI sửa kết quả",
            retry_attempts=retry_attempts,
        )
        try:
            return parse_selected_candidate_id(result.text, valid_ids), str(result.text or "")
        except AIResponseParseError as exc:
            last_error = str(exc)
    raise AIResponseParseError(f"AI trả id sai và repair thất bại. Output gốc: {raw_output[:180]}. {last_error}")


def _preview_ids(valid_ids: set[str], limit: int = 8) -> str:
    ids = sorted(valid_ids)
    head = ids[:limit]
    suffix = "" if len(ids) <= limit else f", ...(+{len(ids) - limit})"
    return ", ".join(head) + suffix


def _preview_text(text: str, limit: int = 220) -> str:
    compact = re.sub(r"\s+", " ", str(text or "")).strip()
    if len(compact) <= limit:
        return compact
    return compact[:limit].rstrip() + "..."

