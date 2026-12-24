"""Client gọi OpenAI Responses API cho AI scoring."""

from __future__ import annotations

import http.client
import json
import os
import urllib.error
import urllib.request
from typing import Any

from features.footage.ai.types import AIEngineError, AIEngineResult


OPENAI_RESPONSES_URL = "https://api.openai.com/v1/responses"


class OpenAIClientError(AIEngineError):
    """Lỗi khi gọi OpenAI API."""


class OpenAIClient:
    """Client nhỏ dùng standard library để tránh thêm dependency."""

    def __init__(self, api_key: str = "", timeout_seconds: int = 45) -> None:
        self.api_key = (api_key or os.environ.get("OPENAI_API_KEY") or "").strip()
        self.timeout_seconds = timeout_seconds

    def create_text_response(self, model: str, messages: list[dict[str, str]], max_output_tokens: int = 128) -> AIEngineResult:
        """Gọi Responses API với input text và trả về output text."""
        instructions, input_text = self._messages_to_response_input(messages)
        return self.create_response(model=model, instructions=instructions, input_data=input_text, max_output_tokens=max_output_tokens)

    def create_content_response(
        self,
        model: str,
        instructions: str,
        content: list[dict[str, Any]],
        max_output_tokens: int = 128,
    ) -> AIEngineResult:
        """Gọi Responses API với content multimodal text/image."""
        input_data = [{"role": "user", "content": content}]
        return self.create_response(model=model, instructions=instructions, input_data=input_data, max_output_tokens=max_output_tokens)

    def create_response(
        self,
        model: str,
        instructions: str,
        input_data: Any,
        max_output_tokens: int = 128,
    ) -> AIEngineResult:
        """Gọi Responses API và trả về output text."""
        if not self.api_key:
            raise OpenAIClientError("Thiếu OpenAI API key.")

        payload = {
            "model": model,
            "instructions": instructions,
            "input": input_data,
            "max_output_tokens": max_output_tokens,
            "store": False,
        }
        effort = self._reasoning_effort_for_model(model)
        if effort:
            payload["reasoning"] = {"effort": effort}
        request = urllib.request.Request(
            OPENAI_RESPONSES_URL,
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
            },
            method="POST",
        )

        try:
            with urllib.request.urlopen(request, timeout=self.timeout_seconds) as response:
                raw_body = response.read().decode("utf-8")
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace") if exc.fp else ""
            raise OpenAIClientError(f"OpenAI HTTP {exc.code}: {self._extract_error_message(body)}") from exc
        except urllib.error.URLError as exc:
            raise OpenAIClientError(f"Không kết nối được OpenAI API: {exc.reason}") from exc
        except TimeoutError as exc:
            raise OpenAIClientError("OpenAI API quá thời gian chờ.") from exc
        except (http.client.HTTPException, OSError) as exc:
            # urlopen không bọc lỗi lúc đọc trả lời (RemoteDisconnected, ConnectionAborted/Reset, IncompleteRead) thành
            # URLError → lọt qua vòng thử lại và dừng cả lượt tìm footage (2026-12-20, 1221_pri B018_A034).
            raise OpenAIClientError(f"Mất kết nối OpenAI API: {type(exc).__name__}: {exc}") from exc

        try:
            raw = json.loads(raw_body)
        except json.JSONDecodeError as exc:
            raise OpenAIClientError("OpenAI trả về response không phải JSON hợp lệ.") from exc

        text = self._extract_output_text(raw)
        if not text:
            raise OpenAIClientError(f"OpenAI không trả về output text. {self._response_debug_summary(raw)}")
        usage = raw.get("usage") if isinstance(raw.get("usage"), dict) else {}
        return AIEngineResult(text=text.strip(), usage=usage, raw=raw)

    @staticmethod
    def _messages_to_response_input(messages: list[dict[str, str]]) -> tuple[str, str]:
        instructions: list[str] = []
        user_parts: list[str] = []
        for message in messages:
            role = message.get("role")
            content = str(message.get("content") or "").strip()
            if not content:
                continue
            if role == "system":
                instructions.append(content)
            else:
                user_parts.append(content)
        return "\n\n".join(instructions), "\n\n".join(user_parts)

    @staticmethod
    def _reasoning_effort_for_model(model: str) -> str:
        """Chọn reasoning effort thấp nhất model hỗ trợ để tiết kiệm token."""
        if model.startswith("gpt-5.6") or model.startswith("gpt-5.4"):
            return "none"
        if model.startswith("gpt-5"):
            return "minimal"
        return ""

    @staticmethod
    def _extract_error_message(body: str) -> str:
        try:
            raw = json.loads(body)
        except json.JSONDecodeError:
            return body[:500] or "Không đọc được lỗi từ OpenAI."
        error = raw.get("error") if isinstance(raw, dict) else {}
        if isinstance(error, dict):
            return str(error.get("message") or error)[:500]
        return str(raw)[:500]

    @staticmethod
    def _extract_output_text(raw: dict[str, Any]) -> str:
        output_text = raw.get("output_text")
        if isinstance(output_text, str) and output_text.strip():
            return output_text

        chunks: list[str] = []
        output = raw.get("output")
        if isinstance(output, list):
            for item in output:
                if not isinstance(item, dict):
                    continue
                content = item.get("content")
                if not isinstance(content, list):
                    continue
                for part in content:
                    if not isinstance(part, dict):
                        continue
                    text = part.get("text")
                    if isinstance(text, str):
                        chunks.append(text)
                    output_text_part = part.get("output_text")
                    if isinstance(output_text_part, str):
                        chunks.append(output_text_part)
        return "\n".join(chunk for chunk in chunks if chunk.strip()).strip()

    @staticmethod
    def _response_debug_summary(raw: dict[str, Any]) -> str:
        status = raw.get("status") or "-"
        incomplete = raw.get("incomplete_details") or raw.get("error") or ""
        output_types: list[str] = []
        output = raw.get("output")
        if isinstance(output, list):
            for item in output[:5]:
                if isinstance(item, dict):
                    item_type = str(item.get("type") or "-")
                    content = item.get("content")
                    if isinstance(content, list):
                        content_types = ",".join(str(part.get("type") or "-") for part in content if isinstance(part, dict))
                        item_type = f"{item_type}[{content_types}]"
                    output_types.append(item_type)
        return f"status={status}; detail={str(incomplete)[:180]}; output_types={output_types}"
