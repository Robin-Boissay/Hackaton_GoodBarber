"""Configuration chargée depuis les variables d'environnement (.env)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from dotenv import load_dotenv

load_dotenv()


@dataclass(frozen=True)
class Settings:
    llm_provider: str = os.getenv("LLM_PROVIDER", "none").strip().lower()
    openai_api_key: str = os.getenv("OPENAI_API_KEY", "").strip()
    openai_model: str = os.getenv("OPENAI_MODEL", "gpt-4o-mini").strip()
    anthropic_api_key: str = os.getenv("ANTHROPIC_API_KEY", "").strip()
    anthropic_model: str = os.getenv("ANTHROPIC_MODEL", "claude-3-5-haiku-latest").strip()
    gemini_api_key: str = os.getenv("GEMINI_API_KEY", "").strip()
    gemini_model: str = os.getenv("GEMINI_MODEL", "gemini-2.5-flash").strip()
    ollama_base_url: str = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434").strip()
    ollama_model: str = os.getenv("OLLAMA_MODEL", "llama3.2").strip()

    tavily_api_key: str = os.getenv("TAVILY_API_KEY", "").strip()
    serper_api_key: str = os.getenv("SERPER_API_KEY", "").strip()
    brave_search_api_key: str = os.getenv("BRAVE_SEARCH_API_KEY", "").strip()

    http_timeout_seconds: float = float(os.getenv("HTTP_TIMEOUT_SECONDS", "8.0"))
    max_pages_per_site: int = int(os.getenv("MAX_PAGES_PER_SITE", "6"))
    user_agent: str = os.getenv(
        "USER_AGENT",
        "GoodBarberHackathonBot/1.0 (+https://github.com/Robin-Boissay/Hackaton_GoodBarber)",
    )


def get_settings() -> Settings:
    return Settings()
