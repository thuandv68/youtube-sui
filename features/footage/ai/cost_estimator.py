"""Ước tính chi phí OpenAI API từ usage token."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class ModelPrice:
    """Giá USD trên 1 triệu token."""

    input_per_mtok: float
    output_per_mtok: float
    cached_input_per_mtok: float | None = None
    cache_write_per_mtok: float | None = None


# Khi OpenAI đổi bảng giá, chỉ cần cập nhật map này.
MODEL_PRICES_USD = {
    "gpt-5-nano": ModelPrice(input_per_mtok=0.05, cached_input_per_mtok=0.005, output_per_mtok=0.40),
    "gpt-5.4-nano": ModelPrice(input_per_mtok=0.20, cached_input_per_mtok=0.02, output_per_mtok=1.25),
    "gpt-5-mini": ModelPrice(input_per_mtok=0.25, cached_input_per_mtok=0.025, output_per_mtok=2.00),
    "gpt-4.1-mini": ModelPrice(input_per_mtok=0.40, cached_input_per_mtok=0.10, output_per_mtok=1.60),
    "gpt-5.4-mini": ModelPrice(input_per_mtok=0.75, cached_input_per_mtok=0.075, output_per_mtok=4.50),
    "gpt-5.6-luna": ModelPrice(input_per_mtok=1.00, cached_input_per_mtok=0.10, output_per_mtok=6.00),
    "gpt-5.6-terra": ModelPrice(input_per_mtok=2.50, cached_input_per_mtok=0.25, output_per_mtok=15.00),
    "gpt-5.6-sol": ModelPrice(input_per_mtok=5.00, cached_input_per_mtok=0.50, output_per_mtok=30.00),
}


@dataclass
class CostEstimate:
    """Kết quả ước tính chi phí."""

    model: str
    input_tokens: int = 0
    output_tokens: int = 0
    cached_tokens: int = 0
    cache_write_tokens: int = 0
    estimated_usd: float = 0.0
    known_price: bool = True


def estimate_openai_cost(model: str, usage: dict[str, Any]) -> CostEstimate:
    """Tính chi phí gần đúng từ usage OpenAI trả về."""
    price = MODEL_PRICES_USD.get(model)
    input_tokens = _int_value(usage.get("input_tokens") or usage.get("prompt_tokens"))
    output_tokens = _int_value(usage.get("output_tokens") or usage.get("completion_tokens"))

    input_details = usage.get("input_tokens_details") if isinstance(usage.get("input_tokens_details"), dict) else {}
    cached_tokens = _int_value(input_details.get("cached_tokens"))
    cache_write_tokens = _int_value(input_details.get("cache_write_tokens"))

    if not price:
        return CostEstimate(
            model=model,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cached_tokens=cached_tokens,
            cache_write_tokens=cache_write_tokens,
            known_price=False,
        )

    billable_input_tokens = max(0, input_tokens - cached_tokens - cache_write_tokens)
    cached_rate = price.cached_input_per_mtok if price.cached_input_per_mtok is not None else price.input_per_mtok
    cache_write_rate = price.cache_write_per_mtok if price.cache_write_per_mtok is not None else price.input_per_mtok
    estimated_usd = (
        billable_input_tokens * price.input_per_mtok
        + cached_tokens * cached_rate
        + cache_write_tokens * cache_write_rate
        + output_tokens * price.output_per_mtok
    ) / 1_000_000

    return CostEstimate(
        model=model,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        cached_tokens=cached_tokens,
        cache_write_tokens=cache_write_tokens,
        estimated_usd=estimated_usd,
    )


def format_cost_usd(value: float) -> str:
    """Format chi phí nhỏ để dễ đọc trong log."""
    if value <= 0:
        return "$0.000000"
    if value < 0.000001:
        return f"${value:.8f}"
    return f"${value:.6f}"


def _int_value(value: Any) -> int:
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError):
        return 0
