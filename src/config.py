"""Configuration chargée depuis les variables d'environnement (.env)."""

from __future__ import annotations

import os
from pathlib import Path
from dataclasses import dataclass, field
from dotenv import load_dotenv

load_dotenv()

# Adresse à laquelle GoodBarber peut télécharger les images copiées localement (route /files/ de l'API).
# Facultatif : le déploiement MCP envoie aussi ces images directement (data URI). Par défaut : poste local.
PUBLIC_BASE_URL = os.getenv("PUBLIC_BASE_URL", "http://localhost:8000").rstrip("/")
OUTPUT_DIR = Path("output")


def _env_str(name: str, default: str) -> str:
    return os.getenv(name, default).strip()


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


@dataclass(frozen=True)
class Settings:
    llm_provider: str = field(default_factory=lambda: _env_str("LLM_PROVIDER", "auto").lower())
    openai_api_key: str = field(default_factory=lambda: _env_str("OPENAI_API_KEY", ""))
    openai_model: str = field(default_factory=lambda: _env_str("OPENAI_MODEL", "gpt-4o-mini"))
    anthropic_api_key: str = field(default_factory=lambda: _env_str("ANTHROPIC_API_KEY", ""))
    anthropic_model: str = field(default_factory=lambda: _env_str("ANTHROPIC_MODEL", "claude-3-5-haiku-latest"))
    gemini_api_key: str = field(default_factory=lambda: _env_str("GEMINI_API_KEY", ""))
    gemini_model: str = field(default_factory=lambda: _env_str("GEMINI_MODEL", "gemini-3.5-flash-lite"))
    gemini_enable_search_collector: bool = field(
        default_factory=lambda: _env_bool("GEMINI_ENABLE_SEARCH_COLLECTOR", True)
    )
    gemini_enable_verifier: bool = field(
        default_factory=lambda: _env_bool("GEMINI_ENABLE_VERIFIER", True)
    )
    legacy_noisy_apis_fallback: bool = field(
        default_factory=lambda: _env_bool("LEGACY_NOISY_APIS_FALLBACK", True)
    )
    ollama_base_url: str = field(default_factory=lambda: _env_str("OLLAMA_BASE_URL", "http://localhost:11434"))
    ollama_model: str = field(default_factory=lambda: _env_str("OLLAMA_MODEL", "llama3.2"))

    tavily_api_key: str = field(default_factory=lambda: _env_str("TAVILY_API_KEY", ""))
    serper_api_key: str = field(default_factory=lambda: _env_str("SERPER_API_KEY", ""))
    brave_search_api_key: str = field(default_factory=lambda: _env_str("BRAVE_SEARCH_API_KEY", ""))

    http_timeout_seconds: float = field(default_factory=lambda: float(_env_str("HTTP_TIMEOUT_SECONDS", "8.0")))
    max_pages_per_site: int = field(default_factory=lambda: int(_env_str("MAX_PAGES_PER_SITE", "10")))
    user_agent: str = field(
        default_factory=lambda: _env_str(
            "USER_AGENT",
            "GoodBarberHackathonBot/1.0 (+https://github.com/Robin-Boissay/Hackaton_GoodBarber)",
        )
    )

    @property
    def effective_llm_provider(self) -> str:
        """Résout 'auto' -> 'gemini' dès que GEMINI_API_KEY est renseignée, sinon 'none'."""
        if self.llm_provider in ("", "auto"):
            return "gemini" if self.gemini_api_key else "none"
        return self.llm_provider

    @property
    def gemini_active(self) -> bool:
        """True si Gemini est configuré et activé (collecteur + vérificateur)."""
        return bool(self.gemini_api_key) and self.effective_llm_provider == "gemini"


# Identité d'un Chrome ordinaire, utilisée seulement quand le client a autorisé l'accès à son site
# (InputQuery.authorized_site) : certains pare-feu refusent CSS, logo et polices aux robots déclarés.
BROWSER_USER_AGENT = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
                      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
MOBILE_USER_AGENT = ("Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 "
                     "(KHTML, like Gecko) Chrome/131.0.0.0 Mobile Safari/537.36")


def get_settings() -> Settings:
    load_dotenv(override=False)
    return Settings()
