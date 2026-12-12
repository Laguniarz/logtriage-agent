"""Application settings, read once from environment variables (and .env locally).

This is the only module that reads LOGTRIAGE_* variables. Everything else receives
a Settings object, which keeps configuration testable and in one place.

Language convention for the whole project: code, comments, logs and CLI messages are
in English. Everything the model reads (prompts, tool and schema descriptions) and the
content it produces is in Polish, because the target users are a Polish on-call team.
"""

import os
from dataclasses import dataclass
from typing import Literal, cast, get_args
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from dotenv import load_dotenv

# Defaults come from the evaluation (eval/RESULTS.md, DECISIONS.md).
DEFAULT_MODEL = "claude-haiku-5-5"  # single-call classification
DEFAULT_AGENT_MODEL = "claude-opus-5-5"  # tool-using agent
DEFAULT_PROMPT = "v2"
Effort = Literal["low", "medium", "high", "xhigh", "max"]
DEFAULT_EFFORT: Effort = "low"
EFFORT_LEVELS: tuple[str, ...] = get_args(Effort)
# Timestamps without a zone: servers usually log in UTC, people write local time.
DEFAULT_LOG_TZ = "UTC"
DEFAULT_TICKET_TZ = "Europe/Warsaw"


@dataclass(frozen=True)
class Settings:
    model: str = DEFAULT_MODEL
    max_tokens: int = 4096
    effort: Effort = DEFAULT_EFFORT
    prompt_version: str = DEFAULT_PROMPT
    max_retries: int = 3
    agent_model: str = DEFAULT_AGENT_MODEL
    log_tz: str = DEFAULT_LOG_TZ
    ticket_tz: str = DEFAULT_TICKET_TZ
    syslog_year: int | None = None  # syslog lines carry no year; None = infer

    def __post_init__(self) -> None:
        if self.effort not in EFFORT_LEVELS:
            raise ValueError(
                f"effort (LOGTRIAGE_EFFORT) must be one of {EFFORT_LEVELS}, got {self.effort!r}"
            )
        for name in ("log_tz", "ticket_tz"):
            value = getattr(self, name)
            try:
                ZoneInfo(value)
            except (ZoneInfoNotFoundError, ValueError) as exc:
                raise ValueError(
                    f"{name} (LOGTRIAGE_{name.upper()}): unknown time zone {value!r}"
                ) from exc


def get_settings() -> Settings:
    """Loads .env (if present) and builds Settings from LOGTRIAGE_* variables.

    ANTHROPIC_API_KEY is deliberately not read here: anthropic.Anthropic() picks it up
    from the environment itself, so the key never passes through our code.
    Variables already set in the environment win over .env, which is also how it works
    in Docker and on Lambda, where there is no .env file.
    """
    load_dotenv()
    env = os.environ.get
    return Settings(
        model=env("LOGTRIAGE_MODEL", DEFAULT_MODEL),
        max_tokens=int(env("LOGTRIAGE_MAX_TOKENS", "4096")),
        effort=cast(Effort, env("LOGTRIAGE_EFFORT", DEFAULT_EFFORT)),  # checked in Settings
        prompt_version=env("LOGTRIAGE_PROMPT", DEFAULT_PROMPT),
        max_retries=int(env("LOGTRIAGE_MAX_RETRIES", "3")),
        agent_model=env("LOGTRIAGE_AGENT_MODEL", DEFAULT_AGENT_MODEL),
        log_tz=env("LOGTRIAGE_LOG_TZ", DEFAULT_LOG_TZ),
        ticket_tz=env("LOGTRIAGE_TICKET_TZ", DEFAULT_TICKET_TZ),
        syslog_year=int(year) if (year := env("LOGTRIAGE_SYSLOG_YEAR")) else None,
    )
