"""Cộng dồn usage/chi phí AI trong 1 lượt chạy và dựng chuỗi log tương ứng.

Tách khỏi `features/footage/application/search_runner.py` vì đây là việc của tầng AI, runner chỉ cần gọi
`track(usage)` sau mỗi lần chấm điểm và `total_message()` khi kết thúc.
Codex CLI tính theo quota ChatGPT nên không quy ra USD như OpenAI API.
"""

from __future__ import annotations

from features.footage.ai.cost_estimator import estimate_openai_cost, format_cost_usd
from features.footage.ai.model_catalog import AI_ENGINE_CODEX_CLI


class AIUsageTracker:
    """Theo dõi số request, token và chi phí ước tính của 1 lượt chạy."""

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self.request_count = 0
        self.total_cost_usd = 0.0
        self.total_input_tokens = 0
        self.total_output_tokens = 0
        self.total_cached_tokens = 0

    def track(self, usage: dict, engine: str, model: str) -> str:
        """Cộng dồn usage của 1 lần gọi AI, trả về đoạn log ngắn để nối vào log dòng đó."""
        if not usage:
            return ""
        if engine == AI_ENGINE_CODEX_CLI:
            self.request_count += 1
            tokens = usage.get("total_tokens")
            if tokens:
                self.total_input_tokens += int(tokens)
                return f" | usage: tokens={tokens}, cost=trong gói ChatGPT"
            return " | usage: cost=trong gói ChatGPT"

        cost = estimate_openai_cost(model, usage)
        self.request_count += 1
        self.total_cost_usd += cost.estimated_usd
        self.total_input_tokens += cost.input_tokens
        self.total_output_tokens += cost.output_tokens
        self.total_cached_tokens += cost.cached_tokens

        parts = [f"input={cost.input_tokens}", f"output={cost.output_tokens}"]
        if cost.cached_tokens:
            parts.append(f"cached={cost.cached_tokens}")
        if cost.cache_write_tokens:
            parts.append(f"cache_write={cost.cache_write_tokens}")
        if cost.known_price:
            parts.append(f"cost≈{format_cost_usd(cost.estimated_usd)}")
        else:
            parts.append("cost=chưa có bảng giá")
        return f" | usage: {', '.join(parts)}"

    def total_message(self, engine: str) -> str:
        """Dựng dòng log tổng kết cuối lượt chạy; rỗng nếu chưa gọi AI lần nào."""
        if self.request_count <= 0:
            return ""
        if engine == AI_ENGINE_CODEX_CLI:
            return (
                f"Tổng chi phí AI: {self.request_count} request qua Codex CLI, "
                f"tokens≈{self.total_input_tokens}, cost=trong gói ChatGPT."
            )
        return (
            "Tổng chi phí AI: "
            f"{self.request_count} request, "
            f"input={self.total_input_tokens}, "
            f"output={self.total_output_tokens}, "
            f"cached={self.total_cached_tokens}, "
            f"cost≈{format_cost_usd(self.total_cost_usd)}."
        )
