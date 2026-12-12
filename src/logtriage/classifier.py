"""Klasyfikacja jednego incydentu przez Claude ze structured output.

Warstwy obsługi błędów:
1. Sieć, limity (429), przeciążenie (529), błędy 5xx: ponawia samo SDK (max_retries,
   z wykładniczym odstępem), więc nie piszemy własnej pętli na te przypadki.
2. stop_reason inny niż end_turn (odmowa, ucięta odpowiedź): błąd ClassificationError,
   bo powtórzenie tego samego zapytania zwykle da ten sam wynik.
3. Odpowiedź niezgodna ze schematem po naszej stronie (np. confidence > 1): jedna
   ponowna próba, potem ClassificationError.

Dlaczego messages.create, a nie messages.parse: parse waliduje JSON od razu, więc przy
odmowie albo uciętej odpowiedzi rzuciłby błąd walidacji, zanim sprawdzimy stop_reason.
Tu najpierw patrzymy na stop_reason, a dopiero potem walidujemy pydantic.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass

import anthropic
from anthropic import transform_schema
from pydantic import ValidationError

from logtriage.config import Settings, get_settings
from logtriage.models import Incident
from logtriage.pricing import cost_usd
from logtriage.prompts import PROMPTS, build_user_message
from logtriage.schemas import Classification

log = logging.getLogger(__name__)

VALIDATION_ATTEMPTS = 2
TRANSIENT_ERRORS = (
    anthropic.APIConnectionError,  # obejmuje też APITimeoutError
    anthropic.RateLimitError,
    anthropic.InternalServerError,  # 5xx, w tym przeciążenie 529
)
# Schemat JSON dla API, wygenerowany z modelu pydantic. Ograniczenia, których API nie
# obsługuje (np. zakres confidence), SDK przenosi do opisu, a my sprawdzamy je sami.
OUTPUT_SCHEMA = transform_schema(Classification)


class ClassificationError(Exception):
    """Nie udało się uzyskać poprawnej klasyfikacji."""


@dataclass(frozen=True)
class ClassificationResult:
    incident_id: str
    classification: Classification
    model: str
    input_tokens: int
    output_tokens: int
    cost_usd: float | None
    latency_s: float
    attempts: int


class Classifier:
    def __init__(
        self,
        settings: Settings | None = None,
        client: anthropic.Anthropic | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        if self.settings.prompt_version not in PROMPTS:
            raise ValueError(f"nieznana wersja promptu: {self.settings.prompt_version}")
        self.system_prompt = PROMPTS[self.settings.prompt_version]
        self.client = client or anthropic.Anthropic(max_retries=self.settings.max_retries)

    def classify(self, incident: Incident) -> ClassificationResult:
        started = time.perf_counter()
        input_tokens = output_tokens = 0
        last_problem = ""

        for attempt in range(1, VALIDATION_ATTEMPTS + 1):
            try:
                response = self.client.messages.create(
                    model=self.settings.model,
                    max_tokens=self.settings.max_tokens,
                    system=self.system_prompt,
                    messages=[{"role": "user", "content": build_user_message(incident)}],
                    output_config={
                        "effort": self.settings.effort,
                        "format": {"type": "json_schema", "schema": OUTPUT_SCHEMA},
                    },
                )
            except TRANSIENT_ERRORS as exc:
                # SDK już ponowiło zapytanie max_retries razy. Błędy konfiguracji
                # (zły klucz, zły model: 401, 400, 404) celowo przepuszczamy dalej,
                # bo dotyczą każdego incydentu i trzeba je naprawić, a nie pominąć.
                raise ClassificationError(
                    f"{incident.id}: API niedostępne po ponowieniach ({type(exc).__name__})"
                ) from exc
            input_tokens += response.usage.input_tokens
            output_tokens += response.usage.output_tokens

            if response.stop_reason == "refusal":
                raise ClassificationError(f"{incident.id}: model odmówił odpowiedzi")
            if response.stop_reason == "max_tokens":
                raise ClassificationError(
                    f"{incident.id}: odpowiedź ucięta, zwiększ LOGTRIAGE_MAX_TOKENS"
                )

            text = next((b.text for b in response.content if b.type == "text"), "")
            try:
                classification = Classification.model_validate_json(text)
            except ValidationError as exc:
                last_problem = f"walidacja odpowiedzi: {exc.error_count()} błędów"
                log.warning("incydent %s, próba %d: %s", incident.id, attempt, last_problem)
                continue

            return ClassificationResult(
                incident_id=incident.id,
                classification=classification,
                model=response.model,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                cost_usd=cost_usd(response.model, input_tokens, output_tokens),
                latency_s=round(time.perf_counter() - started, 2),
                attempts=attempt,
            )

        raise ClassificationError(
            f"{incident.id}: brak poprawnej odpowiedzi po {VALIDATION_ATTEMPTS} próbach "
            f"({last_problem})"
        )
