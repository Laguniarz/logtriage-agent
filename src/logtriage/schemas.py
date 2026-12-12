"""Output schema. The same pydantic model is the JSON schema sent to the API
(structured output) and the validation of the answer on our side.

Field descriptions and class docstrings end up in the schema the model reads,
so they are in Polish like the prompts (see the language note in config.py).
"""

from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field


class Category(StrEnum):
    DATABASE = "database"
    NETWORK = "network"
    SECURITY = "security"
    STORAGE = "storage"
    APPLICATION = "application"
    CERTIFICATE = "certificate"
    ACCESS = "access"
    OTHER = "other"


class Priority(StrEnum):
    P1 = "P1"  # critical outage, customers or revenue affected now
    P2 = "P2"  # serious degradation of an important service
    P3 = "P3"  # limited problem or a risk of failure within days
    P4 = "P4"  # minor, cosmetic, no operational impact


class Classification(BaseModel):
    """Odpowiedź modelu dla jednego incydentu."""

    model_config = ConfigDict(extra="forbid")

    category: Category = Field(description="Główna kategoria techniczna incydentu.")
    priority: Priority = Field(description="Priorytet według skali P1-P4 z instrukcji.")
    probable_cause: str = Field(
        description="Najbardziej prawdopodobna przyczyna źródłowa, jedno zdanie."
    )
    confidence: float = Field(ge=0.0, le=1.0, description="Pewność klasyfikacji od 0.0 do 1.0.")
    suggested_actions: list[str] = Field(
        description="1-3 konkretne następne kroki dla dyżurnego inżyniera."
    )
    needs_human_review: bool = Field(
        description="true, gdy dane są niejednoznaczne lub za mało informacji."
    )


class TriageReport(Classification):
    """Końcowy wynik agenta: klasyfikacja plus dowody i podsumowanie."""

    evidence_ids: list[str] = Field(
        description="Identyfikatory rekordów (z wyników narzędzi), które potwierdzają przyczynę."
    )
    summary: str = Field(description="Podsumowanie incydentu dla dyżurnego, 2-4 zdania.")
