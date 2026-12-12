"""Etap 1: wczytuje przykładowe dane i pokazuje wynik normalizacji.

Uruchom:  uv run python scripts/load_demo.py [pliki...]
"""

import sys
from pathlib import Path

from logtriage.loaders import load_many

DEFAULT_FILES = [Path("data/samples/logs.json"), Path("data/samples/tickets.csv")]


def main() -> None:
    files = [Path(arg) for arg in sys.argv[1:]] or DEFAULT_FILES
    result = load_many(files)

    print(f"Wczytano {len(result.incidents)} incydentów, odrzucono {len(result.errors)}.\n")
    for incident in result.incidents:
        print(
            f"{incident.timestamp:%Y-%m-%d %H:%M} UTC  {incident.source:<6} "
            f"{incident.severity:<8} {incident.service:<14} {incident.message[:60]}"
        )
    if result.errors:
        print("\nOdrzucone rekordy:")
        for error in result.errors:
            print(f"  {error.file} #{error.record}: {error.error}")


if __name__ == "__main__":
    main()
