"""Test riêng OpenAI AI scoring trước khi chạy workflow thật.

Cách chạy nhanh:
    python dev_scripts/test_openai_ai_scoring.py

Có thể truyền model:
    python dev_scripts/test_openai_ai_scoring.py --model gpt-5-mini

Có thể truyền file JSON input:
    python dev_scripts/test_openai_ai_scoring.py --input sample_ai_payload.json

File JSON input có dạng:
{
  "visual_query": "...",
  "avoid": "...",
  "candidates": [
    {"id": "cand_001", "title": "..."}
  ]
}
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


APP_ROOT = Path(__file__).resolve().parents[1]
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

from features.footage.ai.cost_estimator import estimate_openai_cost, format_cost_usd
from features.footage.ai.openai_client import OpenAIClient
from features.footage.ai.prompts import AI_SCORING_SYSTEM_PROMPT
from features.footage.ai.response_parser import parse_selected_candidate_id
from features.footage.ai.model_catalog import DEFAULT_OPENAI_MODEL
from app.settings_service import load_settings


DEFAULT_PAYLOAD = {
    "visual_query": "empty wallet close up, cảm giác thiếu tiền hoặc tài chính cạn kiệt",
    "avoid": "người vui vẻ, cảnh mua sắm, ví đầy tiền",
    "candidates": [
        {"id": "cand_001", "title": "Empty Brown Wallet Held in Hands"},
        {"id": "cand_002", "title": "Happy Woman Shopping with Credit Card"},
        {"id": "cand_003", "title": "Man Using Laptop at Home Looking Stressed"},
    ],
}


def main() -> int:
    parser = argparse.ArgumentParser(description="Test prompt chấm điểm AI của OpenAI.")
    parser.add_argument("--input", help="Đường dẫn tới file JSON payload test.")
    parser.add_argument("--model", help="Model OpenAI cần test.")
    args = parser.parse_args()

    settings = load_settings()
    api_key = settings.openai_api_key
    model = args.model or settings.openai_model or DEFAULT_OPENAI_MODEL
    payload = load_payload(args.input)
    valid_ids = {str(item.get("id")) for item in payload.get("candidates", []) if isinstance(item, dict)}

    messages = [
        {"role": "system", "content": AI_SCORING_SYSTEM_PROMPT},
        {"role": "user", "content": json.dumps(payload, ensure_ascii=False, indent=2)},
    ]

    print(f"MODEL: {model}")
    print(f"VALID IDS: {', '.join(sorted(valid_ids))}")
    print("ĐANG GỌI OPENAI...")

    client = OpenAIClient(api_key=api_key)
    result = client.create_text_response(model=model, messages=messages)
    selected_id = parse_selected_candidate_id(result.text, valid_ids)
    cost = estimate_openai_cost(model, result.usage)

    print("\nTEXT ĐẦU RA")
    print(result.text)
    print("\nID ĐÃ CHỌN (SAU KHI PARSE)")
    print(selected_id)
    print("\nMỨC SỬ DỤNG")
    print(json.dumps(result.usage, ensure_ascii=False, indent=2))
    print("\nCHI PHÍ ƯỚC TÍNH")
    print(format_cost_usd(cost.estimated_usd) if cost.known_price else "Chưa có bảng giá cho model này")
    return 0


def load_payload(path: str | None) -> dict:
    if not path:
        return DEFAULT_PAYLOAD
    payload_path = Path(path)
    return json.loads(payload_path.read_text(encoding="utf-8"))


if __name__ == "__main__":
    raise SystemExit(main())
