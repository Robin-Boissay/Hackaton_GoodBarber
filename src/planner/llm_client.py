"""Client LLM multi-fournisseurs (OpenAI, Anthropic, Gemini, Ollama) avec calcul de tokens et coût."""

from __future__ import annotations

import asyncio
import json
import re
from dataclasses import dataclass, field
from typing import Any

import httpx

from src.config import Settings

# Tarifs indicatifs en USD par million de tokens (input, output)
MODEL_PRICING_PER_1M: dict[str, tuple[float, float]] = {
    "gpt-4o-mini": (0.15, 0.60),
    "gpt-4o": (2.50, 10.00),
    "claude-3-5-haiku-latest": (0.80, 4.00),
    "claude-3-5-sonnet-latest": (3.00, 15.00),
    "gemini-3.5-flash-lite": (0.30, 2.50),
    "gemini-2.5-flash-lite": (0.10, 0.40),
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
    grounding_urls: list[dict[str, str]] = field(default_factory=list)
    search_queries: list[str] = field(default_factory=list)


def estimate_cost_usd(model: str, input_tokens: int, output_tokens: int) -> float:
    in_price, out_price = MODEL_PRICING_PER_1M.get(model, (0.30, 2.50))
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


def _parse_gemini_body(body: dict[str, Any], model: str) -> LLMResponse:
    """Extrait texte (hors blocs de réflexion), usage tokens/coût et groundingMetadata."""
    candidates = body.get("candidates") or []
    if not candidates:
        raise ValueError("Réponse Gemini sans candidat exploitable.")
    cand = candidates[0]
    parts = ((cand.get("content") or {}).get("parts")) or []
    text_parts = [p.get("text", "") for p in parts if isinstance(p, dict) and p.get("text") and not p.get("thought")]
    if not text_parts:
        text_parts = [p.get("text", "") for p in parts if isinstance(p, dict) and p.get("text")]
    raw_text = "\n".join(text_parts).strip()

    usage = body.get("usageMetadata") or {}
    in_tok = int(usage.get("promptTokenCount", 0))
    # Gemini 3.x compte les thoughtsTokenCount dans le tarif de sortie
    out_tok = int(usage.get("candidatesTokenCount", 0)) + int(usage.get("thoughtsTokenCount", 0))

    gm = cand.get("groundingMetadata") or {}
    grounding_urls: list[dict[str, str]] = []
    seen_uris: set[str] = set()
    for chunk in gm.get("groundingChunks") or []:
        web = chunk.get("web") if isinstance(chunk, dict) else None
        if isinstance(web, dict) and web.get("uri"):
            uri = str(web["uri"]).strip()
            if uri and uri not in seen_uris:
                seen_uris.add(uri)
                grounding_urls.append({"url": uri, "title": str(web.get("title") or "").strip()})
    search_queries = [str(q).strip() for q in (gm.get("webSearchQueries") or []) if str(q).strip()]

    return LLMResponse(
        data=_extract_json_block(raw_text),
        provider="gemini",
        model=model,
        input_tokens=in_tok,
        output_tokens=out_tok,
        estimated_cost_usd=estimate_cost_usd(model, in_tok, out_tok),
        grounding_urls=grounding_urls,
        search_queries=search_queries,
    )


async def call_gemini_grounded_json(
    system_prompt: str,
    user_prompt: str,
    settings: Settings,
    *,
    temperature: float = 0.2,
    timeout_sec: float = 30.0,
) -> LLMResponse | None:
    """Appel Gemini avec Google Search Grounding (collecte web réelle + URLs sources)."""
    if not settings.gemini_api_key:
        return None
    url = (
        f"https://generativelanguage.googleapis.com/v1beta/models/"
        f"{settings.gemini_model}:generateContent?key={settings.gemini_api_key}"
    )
    payload: dict[str, Any] = {
        "system_instruction": {"parts": [{"text": system_prompt}]},
        "contents": [{"parts": [{"text": user_prompt}]}],
        "tools": [{"google_search": {}}],
        "generationConfig": {"temperature": temperature},
    }
    async with httpx.AsyncClient(timeout=httpx.Timeout(timeout_sec)) as client:
        resp = await client.post(url, json=payload)
        resp.raise_for_status()
        return _parse_gemini_body(resp.json(), settings.gemini_model)


async def call_gemini_strict_json(
    system_prompt: str,
    user_prompt: str,
    settings: Settings,
    *,
    temperature: float = 0.1,
    timeout_sec: float = 25.0,
    max_retries: int = 2,
) -> LLMResponse | None:
    """Appel Gemini en mode JSON strict (vérification de pertinence & structuration) avec retry sur 500/503."""
    if not settings.gemini_api_key:
        return None
    url = (
        f"https://generativelanguage.googleapis.com/v1beta/models/"
        f"{settings.gemini_model}:generateContent?key={settings.gemini_api_key}"
    )
    payload: dict[str, Any] = {
        "system_instruction": {"parts": [{"text": system_prompt}]},
        "contents": [{"parts": [{"text": user_prompt}]}],
        "generationConfig": {"responseMimeType": "application/json", "temperature": temperature},
    }
    async with httpx.AsyncClient(timeout=httpx.Timeout(timeout_sec)) as client:
        for attempt in range(max_retries + 1):
            resp = await client.post(url, json=payload)
            if resp.status_code in (500, 502, 503, 504) and attempt < max_retries:
                await asyncio.sleep(1.5 * (attempt + 1))
                continue
            resp.raise_for_status()
            return _parse_gemini_body(resp.json(), settings.gemini_model)
    return None


async def call_llm_json(
    system_prompt: str,
    user_prompt: str,
    settings: Settings,
) -> LLMResponse | None:
    """Appelle le LLM configuré pour obtenir un JSON structuré. Retourne None si LLM_PROVIDER=none."""
    provider = settings.effective_llm_provider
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
            return await call_gemini_strict_json(system_prompt, user_prompt, settings, temperature=0.3)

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
