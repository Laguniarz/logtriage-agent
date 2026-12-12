"""Single-incident classification with Claude and structured output.

Error handling layers:
1. Network errors, rate limits (429), overload (529) and 5xx: retried by the SDK itself
   (max_retries, exponential backoff), so there is no custom retry loop for them.
2. stop_reason other than end_turn (refusal, truncated answer): ClassificationError,
   because repeating the same request usually gives the same result.
3. An answer that fails our own validation (e.g. confidence > 1): one more attempt,
   then ClassificationError.

Why messages.create and not messages.parse: parse validates the JSON straight away, so
a refusal or a truncated answer would surface as a validation error before we could look
at stop_reason. Here we check stop_reason first and validate with pydantic afterwards.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass

import anthropic
from anthropic import transform_schema
from anthropic.types import MessageParam, OutputConfigParam
from pydantic import ValidationError

from logtriage.config import Settings, get_settings
from logtriage.models import Incident
from logtriage.pricing import cost_usd
from logtriage.prompts import PROMPTS, build_user_message
from logtriage.schemas import Classification

log = logging.getLogger(__name__)

VALIDATION_ATTEMPTS = 2

TRANSIENT_ERRORS = (
    anthropic.APIConnectionError,  # includes APITimeoutError
    anthropic.RateLimitError,
    anthropic.InternalServerError,  # 5xx, including 529 overloaded
)

# JSON schema for the API, generated from the pydantic model. Constraints the API does not
# support (e.g. the confidence range) are moved into the description by the SDK, and we
# check them ourselves.
OUTPUT_SCHEMA = transform_schema(Classification)


class ClassificationError(Exception):
    """No valid classification could be obtained."""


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
            raise ValueError(f"unknown prompt version: {self.settings.prompt_version}")
        self.system_prompt = PROMPTS[self.settings.prompt_version]
        self.client = client or anthropic.Anthropic(max_retries=self.settings.max_retries)

    def classify(self, incident: Incident) -> ClassificationResult:
        started = time.perf_counter()
        input_tokens = output_tokens = 0
        last_problem = ""
        messages: list[MessageParam] = [{"role": "user", "content": build_user_message(incident)}]
        output_config: OutputConfigParam = {
            "effort": self.settings.effort,
            "format": {"type": "json_schema", "schema": OUTPUT_SCHEMA},
        }
        for attempt in range(1, VALIDATION_ATTEMPTS + 1):
            try:
                response = self.client.messages.create(
                    model=self.settings.model,
                    max_tokens=self.settings.max_tokens,
                    system=self.system_prompt,
                    messages=messages,
                    output_config=output_config,
                )
            except TRANSIENT_ERRORS as exc:
                # The SDK has already retried max_retries times. Configuration errors
                # (bad key, bad model: 401, 400, 404) deliberately pass through, because
                # they affect every incident and must be fixed, not skipped.
                raise ClassificationError(
                    f"{incident.id}: API unavailable after retries ({type(exc).__name__})"
                ) from exc

            input_tokens += response.usage.input_tokens
            output_tokens += response.usage.output_tokens

            if response.stop_reason == "refusal":
                raise ClassificationError(f"{incident.id}: the model refused to answer")
            if response.stop_reason == "max_tokens":
                raise ClassificationError(
                    f"{incident.id}: answer truncated, raise LOGTRIAGE_MAX_TOKENS"
                )

            text = next((b.text for b in response.content if b.type == "text"), "")
            try:
                classification = Classification.model_validate_json(text)
            except ValidationError as exc:
                last_problem = f"answer validation: {exc.error_count()} errors"
                log.warning("incident %s, attempt %d: %s", incident.id, attempt, last_problem)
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
            f"{incident.id}: no valid answer after {VALIDATION_ATTEMPTS} attempts ({last_problem})"
        )
