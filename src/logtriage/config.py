"""Konfiguracja aplikacji czytana ze zmiennych środowiskowych (.env lokalnie)."""

import os
from dataclasses import dataclass

from dotenv import load_dotenv

# Wartości domyślne wynikają z ewaluacji (eval/RESULTS.md, DECISIONS.md).
DEFAULT_MODEL = "claude-haiku-5-5"  # pojedyncza klasyfikacja
DEFAULT_AGENT_MODEL = "claude-opus-5-5"  # agent z narzędziami, jeszcze bez osobnej ewaluacji
DEFAULT_PROMPT = "v2"
# Daty bez strefy: logi z serwerów zwykle są w UTC, zgłoszenia pisane przez ludzi w czasie lokalnym.
# Nadpisywane przez LOGTRIAGE_LOG_TZ i LOGTRIAGE_TICKET_TZ (czytane w loaders.py).
DEFAULT_LOG_TZ = "UTC"
DEFAULT_TICKET_TZ = "Europe/Warsaw"
EFFORT_LEVELS = ("low", "medium", "high", "xhigh", "max")


@dataclass(frozen=True)
class Settings:
    model: str
    max_tokens: int
    effort: str
    prompt_version: str
    max_retries: int
    agent_model: str = DEFAULT_AGENT_MODEL


def get_settings() -> Settings:
    """Ładuje .env (jeśli istnieje) i zwraca ustawienia.

    Klucz ANTHROPIC_API_KEY celowo NIE jest tu czytany: klient anthropic.Anthropic()
    pobiera go sam ze środowiska, więc klucz nigdy nie przechodzi przez nasz kod.
    Uwaga: zmienne już ustawione w środowisku mają pierwszeństwo przed .env
    (tak samo działa to w Dockerze i w chmurze, gdzie pliku .env nie ma).
    """
    load_dotenv()
    effort = os.getenv("LOGTRIAGE_EFFORT", "low")
    if effort not in EFFORT_LEVELS:
        raise ValueError(f"LOGTRIAGE_EFFORT musi być jednym z {EFFORT_LEVELS}, jest {effort!r}")
    return Settings(
        model=os.getenv("LOGTRIAGE_MODEL", DEFAULT_MODEL),
        max_tokens=int(os.getenv("LOGTRIAGE_MAX_TOKENS", "4096")),
        effort=effort,
        prompt_version=os.getenv("LOGTRIAGE_PROMPT", DEFAULT_PROMPT),
        max_retries=int(os.getenv("LOGTRIAGE_MAX_RETRIES", "3")),
        agent_model=os.getenv("LOGTRIAGE_AGENT_MODEL", DEFAULT_AGENT_MODEL),
    )
