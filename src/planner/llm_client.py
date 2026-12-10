"""Client LLM multi-fournisseurs (OpenAI, Anthropic, Gemini, Ollama) avec calcul de tokens et coût."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any

import httpx

from src.config import Settings

# Tarifs indicatifs en USD par million de tokens (input, output)
MODEL_PRICING_PER_1M: dict[str, tuple[float, float]] = {
    "gpt-4o-mini": (0.15, 0.60),
    "gpt-4o": (2.50, 10.00),
    "claude-3-5-haiku-latest": (0.80, 4.00),
    "claude-3-5-sonnet-latest": (3.00, 15.00),
    "gemini-2.5-flash": (0.15, 0.60),
    "gemini-2.0-flash": (0.10, 0.40),
}


@dataclass
class LLMResponse:
    data: dict[str, Any]
    provider: str
    model: str
    input_tokens: int
    output_tokens: int
    estimated_cost_usd: float


def estimate_cost_usd(model: str, input_tokens: int, output_tokens: int) -> float:
    in_price, out_price = MODEL_PRICING_PER_1M.get(model, (0.20, 0.80))
    cost = (input_tokens * in_price + output_tokens * out_price) / 1_000_000.0
    return round(cost, 6)


def _extract_json_block(raw_text: str) -> dict[str, Any]:
    text = raw_text.strip()
    fence = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL)
    if fence:
        text = fence.group(1)
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end != -1:
        text = text[start : end + 1]
    return json.loads(text)


async def call_llm_json(
    system_prompt: str,
    user_prompt: str,
    settings: Settings,
) -> LLMResponse | None:
    """Appelle le LLM configuré pour obtenir un JSON structuré. Retourne None si LLM_PROVIDER=none."""
    provider = settings.llm_provider
    if provider == "none" or not provider:
        return None

    timeout = httpx.Timeout(45.0)
    async with httpx.AsyncClient(timeout=timeout) as client:
        if provider == "openai" and settings.openai_api_key:
            resp = await client.post(
                "https://api.openai.com/v1/chat/completions",
                headers={"Authorization": f"Bearer {settings.openai_api_key}"},
                json={
                    "model": settings.openai_model,
                    "response_format": {"type": "json_object"},
                    "temperature": 0.3,
                    "messages": [
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": user_prompt},
                    ],
                },
            )
            resp.raise_for_status()
            body = resp.json()
            usage = body.get("usage") or {}
            in_tok = int(usage.get("prompt_tokens", 0))
            out_tok = int(usage.get("completion_tokens", 0))
            content = body["choices"][0]["message"]["content"]
            return LLMResponse(
                data=_extract_json_block(content),
                provider="openai",
                model=settings.openai_model,
                input_tokens=in_tok,
                output_tokens=out_tok,
                estimated_cost_usd=estimate_cost_usd(settings.openai_model, in_tok, out_tok),
            )

        if provider == "anthropic" and settings.anthropic_api_key:
            resp = await client.post(
                "https://api.anthropic.com/v1/messages",
                headers={
                    "x-api-key": settings.anthropic_api_key,
                    "anthropic-version": "2023-06-01",
                    "content-type": "application/json",
                },
                json={
                    "model": settings.anthropic_model,
                    "max_tokens": 3000,
                    "temperature": 0.3,
                    "system": system_prompt,
                    "messages": [{"role": "user", "content": user_prompt}],
                },
            )
            resp.raise_for_status()
            body = resp.json()
            usage = body.get("usage") or {}
            in_tok = int(usage.get("input_tokens", 0))
            out_tok = int(usage.get("output_tokens", 0))
            content = body["content"][0]["text"]
            return LLMResponse(
                data=_extract_json_block(content),
                provider="anthropic",
                model=settings.anthropic_model,
                input_tokens=in_tok,
                output_tokens=out_tok,
                estimated_cost_usd=estimate_cost_usd(settings.anthropic_model, in_tok, out_tok),
            )

        if provider == "gemini" and settings.gemini_api_key:
            url = (
                f"https://generativelanguage.googleapis.com/v1beta/models/"
                f"{settings.gemini_model}:generateContent?key={settings.gemini_api_key}"
            )
            resp = await client.post(
                url,
                json={
                    "system_instruction": {"parts": [{"text": system_prompt}]},
                    "contents": [{"parts": [{"text": user_prompt}]}],
                    "generationConfig": {"responseMimeType": "application/json", "temperature": 0.3},
                },
            )
            resp.raise_for_status()
            body = resp.json()
            usage = body.get("usageMetadata") or {}
            in_tok = int(usage.get("promptTokenCount", 0))
            out_tok = int(usage.get("candidatesTokenCount", 0))
            content = body["candidates"][0]["content"]["parts"][0]["text"]
            return LLMResponse(
                data=_extract_json_block(content),
                provider="gemini",
                model=settings.gemini_model,
                input_tokens=in_tok,
                output_tokens=out_tok,
                estimated_cost_usd=estimate_cost_usd(settings.gemini_model, in_tok, out_tok),
            )

        if provider == "ollama":
            resp = await client.post(
                f"{settings.ollama_base_url.rstrip('/')}/api/chat",
                json={
                    "model": settings.ollama_model,
                    "format": "json",
                    "stream": False,
                    "messages": [
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": user_prompt},
                    ],
                },
            )
            resp.raise_for_status()
            body = resp.json()
            in_tok = int(body.get("prompt_eval_count", 0))
            out_tok = int(body.get("eval_count", 0))
            content = body["message"]["content"]
            return LLMResponse(
                data=_extract_json_block(content),
                provider="ollama",
                model=settings.ollama_model,
                input_tokens=in_tok,
                output_tokens=out_tok,
                estimated_cost_usd=0.0,
            )

    return None
