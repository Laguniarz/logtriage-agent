"""Konfiguracja aplikacji czytana ze zmiennych środowiskowych (.env lokalnie)."""

import os
from dataclasses import dataclass

from dotenv import load_dotenv

DEFAULT_MODEL = "claude-opus-5-5"
EFFORT_LEVELS = ("low", "medium", "high", "xhigh", "max")


@dataclass(frozen=True)
class Settings:
    model: str
    max_tokens: int
    effort: str
    prompt_version: str
    max_retries: int


def get_settings() -> Settings:
    """Ładuje .env (jeśli istnieje) i zwraca ustawienia.

    Klucz ANTHROPIC_API_KEY celowo NIE jest tu czytany: klient anthropic.Anthropic()
    pobiera go sam ze środowiska, więc klucz nigdy nie przechodzi przez nasz kod.
    Uwaga: zmienne już ustawione w środowisku mają pierwszeństwo przed .env.
    """
    load_dotenv()
    effort = os.getenv("LOGTRIAGE_EFFORT", "low")
    if effort not in EFFORT_LEVELS:
        raise ValueError(f"LOGTRIAGE_EFFORT musi być jednym z {EFFORT_LEVELS}, jest {effort!r}")
    return Settings(
        model=os.getenv("LOGTRIAGE_MODEL", DEFAULT_MODEL),
        max_tokens=int(os.getenv("LOGTRIAGE_MAX_TOKENS", "4096")),
        effort=effort,
        prompt_version=os.getenv("LOGTRIAGE_PROMPT", "v1"),
        max_retries=int(os.getenv("LOGTRIAGE_MAX_RETRIES", "3")),
    )
