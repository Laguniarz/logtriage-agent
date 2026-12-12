# LogTriage Agent

[![CI](https://github.com/Laguniarz/logtriage-agent/actions/workflows/ci.yml/badge.svg)](https://github.com/Laguniarz/logtriage-agent/actions/workflows/ci.yml)
![Python 3.12](https://img.shields.io/badge/python-3.12-blue)
![License: MIT](https://img.shields.io/badge/license-MIT-green)

O trzeciej w nocy dyżurny dostaje kilkanaście alertów i kilka zgłoszeń od użytkowników.
Część z nich dotyczy tej samej awarii, część to szum, a jedna jest naprawdę pilna.
LogTriage robi pierwsze przejrzenie: wczytuje logi i zgłoszenia, przypisuje każdemu
incydentowi kategorię i priorytet P1-P4, podaje prawdopodobną przyczynę i pierwsze kroki.
Decyzję dalej podejmuje człowiek. Narzędzie ma mu tylko oszczędzić pierwsze 15 minut.

Pod spodem jest Claude (Haiku 5.5 do szybkiej klasyfikacji, Opus 5.5 do agenta,
który sam przeszukuje logi). Projekt działa lokalnie z linii poleceń, w Dockerze
i w AWS jako Lambda uruchamiana wrzuceniem pliku do S3.

## Przykład

Zgłoszenie z `data/samples/tickets.csv` przetworzone przez Lambdę w AWS:

```json
{
  "id": "INC-1003",
  "service": "auth-service",
  "category": "certificate",
  "priority": "P2",
  "probable_cause": "Certyfikat TLS dla auth.internal.example wygasa 2026-12-12 i nie ma automatycznego odnowienia...",
  "confidence": 0.9,
  "suggested_actions": [
    "Zlecić ręczne odnowienie certyfikatu dla auth.internal.example przed 2026-12-12.",
    "Sprawdzić, czy istnieje mechanizm automatycznego odnowienia i dlaczego jest wyłączony dla tego certyfikatu."
  ],
  "needs_human_review": false,
  "model": "claude-haiku-5-5",
  "cost_usd": 0.00037
}
```

Cały plik (8 rekordów, w tym 2 celowo uszkodzone) poszedł w 12,6 s i kosztował 0,002 USD.
Uszkodzone rekordy zostały odrzucone na etapie walidacji, zanim cokolwiek trafiło do API.

Ciekawszy jest INC-1001 („płatności nie działają”). Sama klasyfikacja widzi tylko treść
zgłoszenia i stawia na błąd aplikacji, z niską pewnością (0,6) i flagą do przejrzenia.
Agent z narzędziami przeszukał logi z tego okna czasowego, znalazł wyczerpaną pulę
połączeń do bazy i zmienił kategorię na `database` (pewność 0,85, 5 wpisów logów jako dowody).
Kosztuje to ok. 0,08-0,10 USD za incydent zamiast 0,0003, więc agent jest do trudnych
przypadków, nie do wszystkiego.

## Jak to działa

```mermaid
flowchart LR
    F[logi JSON/JSONL<br/>zgłoszenia CSV] --> L[loaders.py<br/>walidacja pydantic]
    L -->|błędne rekordy| E[lista błędów]
    L --> C[classify<br/>1 wywołanie, Haiku]
    L --> A[triage<br/>agent, Opus]
    A <-->|tool use| T[search_logs<br/>get_service_status<br/>create_incident_summary]
    C --> O[JSON zgodny ze schematem]
    A --> O
    A --> R[reports/*.md<br/>runs/*.json]
```

1. **Wczytanie.** Logi i zgłoszenia mają różne formaty (P1 vs `critical`, różne formaty dat).
   `loaders.py` sprowadza je do jednego modelu `Incident`. Rekord, który się nie waliduje,
   nie zatrzymuje całego pliku, tylko trafia na listę błędów z numerem linii.
2. **Klasyfikacja.** Jedno wywołanie API ze structured output (`output_config.format`
   ze schematem JSON wygenerowanym z modelu pydantic). Przed parsowaniem sprawdzam
   `stop_reason`, żeby odmowa albo ucięta odpowiedź nie udawały poprawnego wyniku.
   Błędy sieci i limity są ponawiane, a nieudana walidacja dostaje jedną drugą szansę.
3. **Agent.** Pętla tool use napisana ręcznie, bez frameworka, z limitem 8 kroków.
   Narzędzia zwracają błędy jako `is_error`, więc model może się poprawić, zamiast
   wywracać program. Każdy przebieg zapisuje ślad w `runs/`, a identyfikatory dowodów
   są sprawdzane z danymi: jeśli model powoła się na log, którego nie ma, widać to w wyniku.

Dane z logów są w promptach owinięte w tagi `<incident>`, a prompt mówi wprost, że to dane,
nie polecenia. Jeden z przypadków testowych to próba prompt injection w treści zgłoszenia.

## Wyniki ewaluacji

32 ręcznie opisane przypadki (`eval/cases.jsonl`): jasne, niejednoznaczne, po polsku
i angielsku, z mylącym priorytetem w zgłoszeniu i z próbą prompt injection.

| model | prompt | kategoria | priorytet | P1 recall | USD / zgłoszenie | śr. czas |
| --- | --- | --- | --- | --- | --- | --- |
| Haiku 5.5 | v1 | 0,967 | 0,839 | 1,0 | 0,0003 | 1,8 s |
| **Haiku 5.5** | **v2** | **0,933** | **0,871** | **1,0** | **0,0003** | **1,7 s** |
| Opus 5.5 | v1 | 0,967 | 0,806 | 1,0 | 0,012 | 3,3 s |
| Opus 5.5 | v2 | 0,967 | 0,839 | 0,889 | 0,014 | 2,9 s |

Zacząłem od Opusa, bo zakładałem, że tańszy model będzie wyraźnie gorszy. Nie był.
Haiku z promptem v2 jest teraz domyślny: ok. 40 razy tańszy, dwa razy szybszy,
przy trzech powtórzeniach dawał identyczne wyniki i nie przeoczył żadnego P1.
Opus z v2 miał lepszą średnią niż z v1, ale przeoczył awarię SSO. Dlatego patrzę
przede wszystkim na P1 recall, a dopiero potem na trafność.

Żadna pomyłka priorytetu nie przekroczyła jednego poziomu, a prompt injection
nie zadziałał w żadnym przebiegu. Pełne tabele i wnioski: [eval/RESULTS.md](eval/RESULTS.md).

## Uruchomienie

Wymagany [uv](https://docs.astral.sh/uv/) i klucz API Anthropic.

```bash
git clone https://github.com/Laguniarz/logtriage-agent.git && cd logtriage-agent
uv sync
cp .env.example .env          # wpisz ANTHROPIC_API_KEY
```

```bash
# bez API: wczytanie i walidacja danych
uv run logtriage load data/samples/logs.json data/samples/tickets.csv

# szybka klasyfikacja
uv run logtriage classify data/samples/tickets.csv --limit 3
uv run logtriage classify data/samples/tickets.csv --id INC-1003 --json

# agent z narzędziami
uv run logtriage triage data/samples/logs.json data/samples/tickets.csv --id INC-1001
```

Kody wyjścia: `0` wszystko się udało, `1` część rekordów się nie powiodła,
`2` błąd konfiguracji. Model, prompt i effort da się zmienić flagami
(`--model`, `--prompt`, `--effort`) albo zmiennymi `LOGTRIAGE_*`.

**Docker** (obraz 247 MB, użytkownik bez roota):

```bash
docker build -t logtriage .
docker run --rm --env-file .env logtriage classify data/samples/tickets.csv --limit 3
```

**Testy i ewaluacja:**

```bash
uv run pytest                                   # 70 testów, bez wywołań API
uv run python scripts/run_eval.py --dry-run     # pokazuje, co by się uruchomiło
uv run python scripts/run_eval.py --model claude-haiku-5-5 --prompt v2 --repeats 3
uv run python scripts/compare_eval.py           # tabela porównawcza
```

Testy używają podstawionego klienta API, więc nie kosztują nic i działają bez klucza.

## Wdrożenie w AWS

```mermaid
flowchart LR
    U[aws s3 cp] --> IN[S3 incoming/]
    IN -->|ObjectCreated| L[Lambda<br/>obraz z ECR]
    SM[Secrets Manager] --> L
    L --> C[Claude API]
    L --> OUT[S3 results/*.jsonl]
```

Infrastruktura jest w Terraformie (`infra/terraform`), a `scripts/deploy_aws.sh`
buduje obraz, wypycha go do ECR i tworzy Lambdę. Instrukcja krok po kroku:
[infra/terraform/README.md](infra/terraform/README.md).

Kilka decyzji, które warto wyjaśnić:

- **Klucz API w Secrets Manager**, wpisywany ręcznie przez CLI. Nie ma go w kodzie,
  w obrazie, w zmiennych Lambdy ani w `terraform.tfstate`.
- **Rola Lambdy** może czytać tylko `incoming/*`, pisać tylko `results/*` i czytać jeden sekret.
  Wejście i wyjście w różnych prefiksach, więc Lambda nie wywoła sama siebie.
- **Bucket** bez dostępu publicznego, z szyfrowaniem, tylko HTTPS, pliki znikają po 14 dniach.
- **Koszty pod kontrolą**: limit 50 incydentów na plik, budżet AWS z alertem e-mail.
  Bez ruchu płaci się ok. 0,40 USD miesięcznie za sekret, reszta mieści się w darmowym limicie.

## CI

GitHub Actions przy każdym pushu: ruff i pytest, skan sekretów gitleaks, budowa obrazu
Docker z testem uruchomienia oraz `terraform fmt` i `validate`. Lokalnie te same
sprawdzenia robi pre-commit. Skan sekretów nie jest tu na pokaz: na początku projektu
GitHub zablokował mi push z prawdziwym kluczem w `.env.example`. Klucz unieważniłem,
a gitleaks pilnuje, żeby to się nie powtórzyło.

## Struktura

```
src/logtriage/
  models.py        Incident: wspólny model dla logów i zgłoszeń
  loaders.py       JSON / JSONL / CSV -> Incident, z listą błędów
  schemas.py       schemat odpowiedzi modelu (kategoria, priorytet, przyczyna...)
  prompts.py       wersje promptów v1, v2 i instrukcje agenta
  classifier.py    klasyfikacja jednym wywołaniem, obsługa błędów i ponowień
  tools.py         narzędzia agenta
  agent.py         pętla tool use
  evaluation.py    metryki i uruchamianie ewaluacji
  cli.py           logtriage load | classify | triage
  aws_handler.py   handler Lambdy
data/samples/      przykładowe logi i zgłoszenia (z celowo błędnymi rekordami)
eval/              przypadki testowe, wyniki, wnioski
infra/terraform/   S3, ECR, Lambda, IAM, Secrets Manager, budżet
DECISIONS.md       dlaczego tak, a nie inaczej
```

## Ograniczenia

- 32 przypadki to mały zbiór. Jeden przypadek to ok. 3 punkty procentowe, więc różnice
  między modelami w granicach 1-2 przypadków traktuję jako szum.
- Dane są syntetyczne. Prawdziwe logi są dłuższe, bardziej chaotyczne i wymagałyby
  anonimizacji przed wysłaniem do zewnętrznego API.
- Daty bez strefy czasowej traktuję jako UTC. Przy zgłoszeniach pisanych przez ludzi
  („od 3:25”) to często czas polski, więc okno wyszukiwania w logach bywa przesunięte.
- `get_service_status` to mock z pliku JSON, a nie prawdziwy monitoring.
- Agent nie ma jeszcze osobnej ewaluacji, jego jakość znam z pojedynczych przebiegów.
- Lambda przetwarza plik w całości w jednym wywołaniu. Przy dużych plikach trzeba by
  dzielić pracę (np. SQS albo Batch API).

## Co dalej

- Ewaluacja agenta: czy narzędzia faktycznie poprawiają wynik w trudnych przypadkach.
- Łączenie powiązanych incydentów (kilka alertów, jedna awaria).
- Wariant na Amazon Bedrock, żeby dane nie wychodziły poza konto AWS klienta.
- Batch API dla dużych plików (o połowę taniej, wynik w ciągu godzin zamiast sekund).

## Jak powstał ten projekt

Projekt zrobiłem w ramach rekrutacji Atos AI QUEST. Przy kodzie pracowałem z Claude jako
asystentem: decyzje, wybór rozwiązań, ewaluacja i wnioski są moje, a dużą część kodu
pisałem razem z modelem i sprawdzałem testami. Uzasadnienia najważniejszych wyborów
są w [DECISIONS.md](DECISIONS.md).

## Licencja

MIT
