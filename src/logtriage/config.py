"""Konfiguracja aplikacji czytana ze zmiennych środowiskowych (.env lokalnie)."""

import os
from dataclasses import dataclass

from dotenv import load_dotenv

DEFAULT_MODEL = "claude-opus-5-5"


@dataclass(frozen=True)
class Settings:
    model: str
    max_tokens: int


def get_settings() -> Settings:
    """Ładuje .env (jeśli istnieje) i zwraca ustawienia.

    Klucz ANTHROPIC_API_KEY celowo NIE jest tu czytany: klient anthropic.Anthropic()
    pobiera go sam ze środowiska, więc klucz nigdy nie przechodzi przez nasz kod.
    """
    load_dotenv()
    return Settings(
        model=os.getenv("LOGTRIAGE_MODEL", DEFAULT_MODEL),
        max_tokens=int(os.getenv("LOGTRIAGE_MAX_TOKENS", "2048")),
    )
