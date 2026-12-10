"""Les tests ne dépendent jamais du .env local : ni appel Gemini, ni recherche web payante.

get_settings() relit le .env sans écraser les variables déjà présentes : les fixer ici (même vides)
suffit. Les tests qui simulent Gemini passent leurs propres Settings explicitement.
"""

from __future__ import annotations

import pytest

OFFLINE_ENV = {
    "LLM_PROVIDER": "none",
    "GEMINI_API_KEY": "",
    "OPENAI_API_KEY": "",
    "ANTHROPIC_API_KEY": "",
    "TAVILY_API_KEY": "",
    "SERPER_API_KEY": "",
    "BRAVE_SEARCH_API_KEY": "",
}


@pytest.fixture(autouse=True)
def _offline_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for k, v in OFFLINE_ENV.items():
        monkeypatch.setenv(k, v)
