"""Etap 0: pierwsze wywołanie API Claude.

Uruchom:  uv run python scripts/hello.py
"""

import anthropic

from logtriage.config import get_settings

PRICE_INPUT_PER_MTOK = 4.0  # USD za 1 mln tokenów wejścia (Opus 5.5)
PRICE_OUTPUT_PER_MTOK = 20.0  # USD za 1 mln tokenów wyjścia (Opus 5.5)


def main() -> None:
    settings = get_settings()

    client = anthropic.Anthropic()

    response = client.messages.create(
        model=settings.model,
        max_tokens=settings.max_tokens,
        messages=[{"role": "user", "content": "Wyjaśnij w 2 zdaniach, czym jest incydent IT."}],
    )

    if response.stop_reason != "end_turn":
        print(f"UWAGA: stop_reason = {response.stop_reason}")

    for block in response.content:
        if block.type == "text":
            print(block.text)

    usage = response.usage
    cost = (
        usage.input_tokens * PRICE_INPUT_PER_MTOK + usage.output_tokens * PRICE_OUTPUT_PER_MTOK
    ) / 1_000_000
    print(f"\nmodel: {response.model}")
    print(f"tokeny: wejście={usage.input_tokens}, wyjście={usage.output_tokens}")
    print(f"koszt: {cost:.5f} USD")


if __name__ == "__main__":
    main()
