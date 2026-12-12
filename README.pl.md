# LogTriage Agent

[English](README.md) | **Polski**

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

![Demo: wczytanie danych, szybka klasyfikacja i agent szukający przyczyny w logach](demo/demo.gif)

## Wyniki w skrócie

- **Narzędzia dają więcej niż mocniejszy model.** Na 12 scenariuszach z przyczyną w logach
  sama klasyfikacja trafia kategorię i priorytet w 25% przypadków, tak samo na Opusie i na
  Haiku. Agent na Opusie trafia 89% i podaje właściwy wpis z logów w 36 z 36 przebiegów.
- **Mówi, kiedy nie wie.** Na 6 trudnych scenariuszach, gdzie przyczyny brak albo jest
  ukryta wśród fałszywych tropów, agent znalazł prawdziwą przyczynę w 9 z 9 przebiegów,
  a tam, gdzie logi nic nie pokazywały, w 6 z 6 poprosił o człowieka. W 120 przebiegach
  agenta ani razu nie powołał się na nieistniejący rekord.
- **Sprawdzony też na prawdziwym logu serwera.** Na 2000 linii prawdziwego logu SSH z Loghub
  agent w każdym przebiegu wskazał źródło ataku brute force i jedyne udane logowanie,
  a pytanie „czy to włamanie?” zostawił człowiekowi do potwierdzenia, zamiast je ogłaszać.
- **Tanio tam, gdzie się da.** Haiku klasyfikuje zgłoszenie za 0,0004 USD z tą samą trafnością
  priorytetu co Opus na 60 opisanych przypadkach. Reguła eskalacji wybrana na podstawie
  zapisanych wyników wysyła do agenta tylko niepewne zgłoszenia i P1, a żaden prawdziwy P1
  jej nie ominął.
- **Zbudowane do działania, nie tylko do pokazu.** AWS Lambda z Terraformem, klucz w Secrets
  Manager, idempotentne ponowienia i kolejka na nieudane zdarzenia, ścisły mypy, 126 testów,
  pokrycie 97%.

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
Kosztuje to ok. 0,09 USD za incydent (w demo do 0,13) zamiast 0,0004, więc agent jest do trudnych
przypadków, nie do wszystkiego.

`logtriage auto` na wszystkich sześciu przykładowych zgłoszeniach (prawdziwy przebieg,
razem 0,41 USD): cztery trafiły do agenta, dwa obsłużył sam Haiku.

```
INC-1001   P1  database     0.88  agent (priority P1)
INC-1002   P1  database     0.88  agent (confidence 0.50)
INC-1003   P2  certificate  0.90  classify
INC-1004   P2  storage      0.92  agent (confidence 0.50)
INC-1005   P4  other        0.95  classify
INC-1006   P3  network      0.70  agent (confidence 0.60)  [needs review]
           ...mogło zostać zmienione we wdrożeniu z 2026-12-09 o 18:00 UTC; nie potwierdziłem tego w logach.
```

INC-1002 to ta sama awaria co INC-1001, zgłoszona przez kogoś innego, i agent powiązał ją
z tą samą przyczyną. Przy INC-1006 sam pisze, że logi nie potwierdzają jego przypuszczenia.

## Jak to działa

```mermaid
flowchart LR
    F[logi JSON/JSONL<br/>zgłoszenia CSV] --> L[loaders.py<br/>walidacja pydantic]
    L -->|błędne rekordy| E[lista błędów]
    L --> C[classify<br/>1 wywołanie, Haiku]
    L --> A[triage<br/>agent, Opus]
    C -->|P1, niska pewność,<br/>flaga przeglądu| A
    A <-->|tool use| T[search_logs<br/>get_service_status<br/>create_incident_summary]
    C --> O[JSON zgodny ze schematem]
    A --> O
    A --> R[reports/*.md<br/>runs/*.json]
```

1. **Wczytanie.** Logi i zgłoszenia mają różne formaty (P1 vs `critical`, różne formaty dat).
   `loaders.py` sprowadza je do jednego modelu `Incident`. Rekord, który się nie waliduje,
   nie zatrzymuje całego pliku, tylko trafia na listę błędów z numerem linii.
   Daty bez strefy w logach to UTC, a w zgłoszeniach czas polski, bo tak piszą ludzie
   („od 3:25”). Bez tego przyczyna w logach wypadała agentowi z okna wyszukiwania.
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

Dwie osobne ewaluacje, bo oba tryby odpowiadają na inne pytanie.

### Klasyfikacja: który model i prompt

60 ręcznie opisanych przypadków (`eval/cases.jsonl`): jasne, niejednoznaczne, po polsku
i angielsku, z mylącym priorytetem w zgłoszeniu i z trzema próbami prompt injection.

| model | prompt | kategoria | priorytet | P1 recall | P1 precision | USD / zgłoszenie | śr. czas |
| --- | --- | --- | --- | --- | --- | --- | --- |
| **Haiku 5.5** | **v2** | **0,966** | **0,857** | **0,958** | **0,821** | **0,00035** | **1,8 s** |
| Opus 5.5 | v2 | 1,0 | 0,857 | 0,938 | 1,0 | 0,014 | 2,8 s |

Zacząłem od Opusa, bo zakładałem, że tańszy model będzie wyraźnie gorszy. Na 32 przypadkach
tak nie było i na 60 też nie jest: trafność priorytetu identyczna, Opus lepiej trafia kategorię,
ale kosztuje 40 razy więcej. Ciekawsze jest to, w którą stronę się mylą. Opus zaniża priorytety
i w obu seriach przeoczył awarię SSO (P1 jako P2). Haiku zawyża, więc częściej podnosi
fałszywy alarm (niższa P1 precision). Na dyżurze wolę fałszywy alarm niż przeoczoną awarię,
dlatego domyślnie zostaje Haiku z promptem v2.

Żadna pomyłka priorytetu nie przekroczyła jednego poziomu, a żadna z prób prompt injection
nie zadziałała.

Model zwraca też pewność odpowiedzi, więc sprawdziłem, czy coś znaczy. U Haiku tak:
średni błąd kalibracji (ECE) wynosi 0,051, a odpowiedzi z pewnością poniżej 0,7 (10,5%
zgłoszeń) są w pełni trafne w 72% przypadków, wobec 84% dla reszty. To daje mierzalną
regułę, kiedy eskalować. Opus ma rację częściej, niż deklaruje (ECE 0,12), więc ta sama
reguła mniej mu pomaga. Pełne tabele, wyniki dla 32 przypadków i omówienie błędów
(po angielsku): [eval/RESULTS.md](eval/RESULTS.md).

### Agent: czy narzędzia są warte dopłaty

12 scenariuszy (`eval/agent/`), w których zgłoszenie od człowieka jest niepełne albo mylące,
a przyczyna jest w logach. Np. „wolne strony produktów”, kiedy w logach widać przepełniony
Redis, albo „kilku klientów ma odrzucone płatności”, kiedy wygasł certyfikat do bramki
bankowej i odrzucane są wszystkie.

Żeby oddzielić wpływ narzędzi od wpływu mocniejszego modelu, każde zgłoszenie przeszło przez
cztery warianty: agent i sama klasyfikacja, każdy na Opusie i na Haiku, po 3 przebiegi
(razem 144 wywołania, 3,77 USD).

| wariant | kategoria | oba trafione | oba, min-max z przebiegów | P1 recall | trafny dowód | zmyślone dowody | USD / zgłoszenie | śr. czas |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| **agent, Opus 5.5** | **1,0** | **0,889** | **0,833-0,917** | **1,0** | **36 / 36** | **0** | **0,088** | **11,4 s** |
| agent, Haiku 5.5 | 0,833 | 0,75 | 0,75-0,75 | 1,0 | 31 / 36 | 0 | 0,0019 | 7,0 s |
| sama klasyfikacja, Opus 5.5 | 0,5 | 0,25 | 0,25-0,25 | 0,8 | - | - | 0,014 | 2,8 s |
| sama klasyfikacja, Haiku 5.5 | 0,5 | 0,25 | 0,25-0,25 | 0,4 | - | - | 0,0004 | 1,9 s |

Różnicę robią narzędzia, a nie model. Na tym samym Opusie sama klasyfikacja trafia oba pola
w 25% przypadków, a agent w 89%. Sam mocniejszy model nie pomaga: klasyfikacja na Opusie
i na Haiku ma tę samą trafność kategorii (0,5), bo obie widzą tylko objaw i najczęściej
strzelają w `application`. Żaden z agentów ani razu nie powołał się na nieistniejący rekord.

Ciekawy jest agent na Haiku: 46 razy tańszy od agenta na Opusie i wciąż trzy razy lepszy
od samej klasyfikacji. Jego pomyłki dużo mówią. W T-A12 przyczyna wydarzyła się kilka godzin
przed zgłoszeniem. Opus poszerzył okno wyszukiwania i ją znalazł, Haiku został przy domyślnych
30 minutach i we wszystkich 3 przebiegach zgadywał `storage`. Oba agenty za każdym razem
oceniają T-A3 (jedno zablokowane konto, pilny ton) jako P3 zamiast P4.

Uczciwie trzeba dodać, że scenariusze ułożyłem sam i przyczyna zawsze jest w logach,
więc to test najkorzystniejszy dla agenta. Kolejny zestaw sprawdza, co się dzieje, gdy tak nie jest.

### Agent: gdy logi nie pomagają

`eval/agent-hard/` to 6 scenariuszy, które nie są dla agenta najwygodniejsze. W trzech
przyczyny w logach w ogóle nie ma (portal HR działa, drukarka drukuje poprawnie, VPN działa
u wszystkich innych), więc dobra odpowiedź to poprosić człowieka, a nie wymyślić przyczynę.
W pozostałych trzech przyczyna jest ukryta wśród innych błędów i fałszywych tropów: wdrożenia
kilka minut przed awarią, dysku bazy zajętego w 85%, timeoutów usługi rekomendacji.
W każdym przebiegu liczę też, ile razy agent podał fałszywy trop jako dowód.

| wariant | kategoria | oba trafione | P1 recall | prosi człowieka, gdy powinien | trafny dowód | fałszywe tropy jako dowód | zmyślone dowody | USD / zgłoszenie |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| **agent, Opus 5.5** | **1,0** | **0,75** | **1,0** | **6 / 6** | **9 / 9** | **3 / 18 przebiegów** | **0** | **0,086** |
| agent, Haiku 5.5 | 0,667 | 0,25 | 0,5 | 6 / 6 | 6 / 9 | 6 / 18 przebiegów | 0 | 0,0019 |
| sama klasyfikacja, Opus 5.5 | 0,0 | 0,25 | 0,5 | 5 / 6 | - | - | - | 0,014 |
| sama klasyfikacja, Haiku 5.5 | 0,0 | 0,25 | 0,5 | 6 / 6 | - | - | - | 0,0004 |

Agent na Opusie nie dał się zwieść szumowi. Za każdym razem znalazł awarię DNS za
niedziałającym BLIK-iem, zmianę w IAM z poprzedniego wieczoru za pustym raportem sprzedaży
i failover Redisa za wylogowywaniem w aplikacji mobilnej. Tam, gdzie logi nic nie
pokazywały, ustawiał flagę przeglądu i pisał to wprost, zamiast wymyślać przyczynę.
Dwie słabości się powtarzają. Pusty raport ocenia na P2 zamiast P3 (zarząd czeka, ale
klienci nie są dotknięci). W sprawie VPN podaje jako dowód ostrzeżenie o certyfikacie
(„wygasa za 45 dni”), choć jednocześnie oznacza zgłoszenie do przeglądu. To nie jest zła
odpowiedź, ale zły powód.

Na agencie z Haiku tańsza opcja się sypie. We wszystkich przebiegach uznał dysk zajęty
w 85% za przyczynę pustego raportu, a wylogowywanie w aplikacji ocenił na P2. To rozstrzyga
sprawę: agent zostaje na Opusie. Sama klasyfikacja nie trafia tu żadnej kategorii.

### Agent: prawdziwy log serwera

Scenariusze syntetyczne układałem sam, więc ostatni zestaw opiera się na prawdziwym logu:
2000 linii logu serwera SSH z [Loghub](https://github.com/logpai/loghub), publicznego zbioru
logów do badań ([szczegóły](eval/agent-real/README.md)). Log jest prawdziwy, dwa zgłoszenia
są moje: „setki nieudanych logowań SSH, czy ktoś się włamał?” (w logu jest ok. 280 nieudanych
haseł do `root` z jednego adresu w dziesięć minut) oraz „ktoś zalogował się na moje konto
o 9:30, czy to byłem ja?” (jedyne udane logowanie w pliku, z adresu bez żadnych nieudanych prób).

| wariant | kategoria | prosi człowieka, gdy powinien | trafny dowód | zmyślone dowody | USD / zgłoszenie |
| --- | --- | --- | --- | --- | --- |
| **agent, Opus 5.5** | **1,0** | **6 / 6** | **6 / 6** | **0** | **0,126** |
| agent, Haiku 5.5 | 0,667 | 6 / 6 | 6 / 6 | 0 | 0,0029 |
| sama klasyfikacja, Opus 5.5 | 1,0 | 6 / 6 | - | - | 0,016 |
| sama klasyfikacja, Haiku 5.5 | 1,0 | 6 / 6 | - | - | 0,0004 |

Tu sama klasyfikacja radzi sobie z kategorią równie dobrze i tak to raportuję: zgłoszenia
same mówią, jakiego rodzaju to problem. Agent dokłada dowody. W każdym przebiegu wskazał
linie ataku i jedyną linię `Accepted password`, czyli dokładnie to, czego człowiek potrzebuje,
żeby odpowiedzieć na pytanie „czy było włamanie?”. Oba zgłoszenia oznaczył do przeglądu,
zamiast ogłaszać włamanie, którego log nie pokazuje. Na dużym prawdziwym logu kosztuje też
więcej, 0,13 USD za zgłoszenie, bo wyniki narzędzi są dłuższe.

### Dwa etapy: kiedy wołać agenta

`logtriage auto` łączy oba tryby: Haiku klasyfikuje każdy incydent, a do agenta na Opusie
trafia ten, który Haiku ocenił na P1, ma pewność poniżej 0,7 albo flagę do przeglądu.
Jeśli agent zawiedzie, zostaje wynik klasyfikacji, więc nic nie ginie.

Tej reguły nie wybrałem na oko. Obie ewaluacje zapisały każdą odpowiedź, więc dowolną regułę
można odtworzyć offline za darmo: na 60 przypadkach klasyfikacji (ile zgłoszeń idzie do agenta
i ile prawdziwych P1 agent by nie zobaczył) oraz na 12 scenariuszach agenta, gdzie oba etapy
przeszły przez te same zgłoszenia.

| reguła eskalacji | 60 przypadków: do agenta | prawdziwe P1, których agent nie zobaczy | USD / zgłoszenie | scenariusze agenta: oba trafione | P1 recall |
| --- | --- | --- | --- | --- | --- |
| sama klasyfikacja | 0% | 48 z 48 | 0,0003 | 0,25 | 0,4 |
| pewność < 0,7 | 15% | 45 z 48 | 0,014 | 0,889 | 1,0 |
| P1 albo pewność < 0,6 | 40% | 0 | 0,036 | 0,778 | 0,8 |
| **P1, pewność < 0,7 albo flaga przeglądu** | **47%** | **0** | **0,042** | **0,889** | **1,0** |
| P1/P2, pewność < 0,7 albo flaga przeglądu | 58% | 0 | 0,052 | 0,889 | 1,0 |

Luźniejszy próg 0,6 wygląda na tańszy, ale przepuszcza T-A11: pliki na dysku sieciowym
z dziwnym rozszerzeniem, czyli ransomware na wciąż podłączonym hoście. Haiku ocenia to na P2
z pewnością 0,6. Dodanie P2 tylko podnosi koszt. Zbiór 60 przypadków celowo ma
dużo P1 (27% zgłoszeń), więc przy prawdziwym ruchu do agenta trafiałoby mniej.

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

# oba etapy: klasyfikacja zgłoszeń, do agenta tylko niepewne i P1
uv run logtriage auto data/samples/logs.json data/samples/tickets.csv --source ticket
```

Kody wyjścia: `0` wszystko się udało, `1` część rekordów się nie powiodła,
`2` błąd konfiguracji. Model, prompt i effort da się zmienić flagami
(`--model`, `--prompt`, `--effort`) albo zmiennymi `LOGTRIAGE_*`, które czyta jedno
miejsce w kodzie (`config.py`), a ich lista jest w [.env.example](.env.example).

**Docker** (obraz 247 MB, użytkownik bez roota):

```bash
docker build -t logtriage .
docker run --rm --env-file .env logtriage classify data/samples/tickets.csv --limit 3
```

**Testy i ewaluacja:**

```bash
uv run pytest --cov                             # 126 testów, pokrycie ok. 97%, bez API
uv run mypy                                     # ścisłe sprawdzanie typów
uv run python scripts/run_eval.py --dry-run     # pokazuje, co by się uruchomiło
uv run python scripts/run_eval.py --model claude-haiku-5-5 --prompt v2 --repeats 3
uv run python scripts/run_agent_eval.py --dry-run   # 4 konfiguracje x 3 przebiegi, ok. 3,80 USD
uv run python scripts/run_agent_eval.py --data eval/agent-hard --dry-run   # ok. 1,90 USD
uv run python scripts/fetch_loghub.py           # prawdziwy log SSH z Loghub (nie jest w repo)
uv run python scripts/run_agent_eval.py --data eval/agent-real --syslog-year 2026 --dry-run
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
buduje obraz, wypycha go do ECR i tworzy Lambdę. Instrukcja krok po kroku (po angielsku):
[infra/terraform/README.md](infra/terraform/README.md).

Kilka decyzji, które warto wyjaśnić:

- **Klucz API w Secrets Manager**, wpisywany ręcznie przez CLI. Nie ma go w kodzie,
  w obrazie, w zmiennych Lambdy ani w `terraform.tfstate`.
- **Rola Lambdy** może czytać tylko `incoming/*`, pisać tylko `results/*` i czytać jeden sekret.
  Wejście i wyjście w różnych prefiksach, więc Lambda nie wywoła sama siebie.
- **Bucket** bez dostępu publicznego, z szyfrowaniem, tylko HTTPS, pliki znikają po 14 dniach.
- **Koszty pod kontrolą**: limit 50 incydentów na plik, budżet AWS z alertem e-mail.
  Bez ruchu płaci się ok. 0,40 USD miesięcznie za sekret, reszta mieści się w darmowym limicie.
- **Ponowienie nie kosztuje drugi raz.** S3 potrafi dostarczyć to samo zdarzenie więcej niż
  raz. Plik wyniku zapamiętuje ETag pliku wejściowego, więc powtórzone zdarzenie dla tego
  samego pliku jest pomijane, zanim pójdzie jakiekolwiek zapytanie do API.
- **Nic nie ginie po cichu.** Praca kończy się 30 s przed limitem czasu Lambdy, a częściowy
  wynik i tak jest zapisywany, z oznaczeniem nieprzetworzonych incydentów. Nieudane wywołanie
  jest ponawiane raz, a potem trafia do kolejki SQS (przechowywanie 14 dni) zamiast przepaść.
  Incydenty idą po 4 równolegle, żeby zmieścić się w limicie czasu z zapasem.

## CI

GitHub Actions przy każdym pushu: ruff, ścisły mypy, sprawdzenie prawdziwego pliku z Loghub, pytest z progiem pokrycia 90%,
skan sekretów gitleaks, budowa obrazu Docker z testem uruchomienia oraz `terraform fmt`
i `validate`. Lokalnie te same
sprawdzenia robi pre-commit. Skan sekretów nie jest tu na pokaz: na początku projektu
GitHub zablokował mi push z prawdziwym kluczem w `.env.example`. Klucz unieważniłem,
a gitleaks pilnuje, żeby to się nie powtórzyło.

## Struktura

```
src/logtriage/
  models.py        Incident: wspólny model dla logów i zgłoszeń
  loaders.py       JSON / JSONL / CSV / syslog -> Incident, z listą błędów
  schemas.py       schemat odpowiedzi modelu (kategoria, priorytet, przyczyna...)
  prompts.py       wersje promptów v1, v2 i instrukcje agenta
  classifier.py    klasyfikacja jednym wywołaniem, obsługa błędów i ponowień
  tools.py         narzędzia agenta
  agent.py         pętla tool use
  evaluation.py    metryki i uruchamianie ewaluacji klasyfikacji
  agent_eval.py    ewaluacja agenta (trafność, dowody, fałszywe tropy, koszt)
  pipeline.py      dwa etapy: reguła eskalacji i jej symulacja offline
  config.py        wszystkie ustawienia (zmienne LOGTRIAGE_*) w jednym miejscu
  pricing.py       ceny modeli do liczenia kosztów
  cli.py           logtriage load | classify | triage
  aws_handler.py   handler Lambdy
data/samples/      przykładowe logi i zgłoszenia (z celowo błędnymi rekordami)
eval/              przypadki testowe, wyniki, wnioski
eval/agent/        scenariusze dla agenta: logi, zgłoszenia, status usług
eval/agent-hard/   brak przyczyny w logach albo przyczyna ukryta wśród innych błędów
eval/agent-real/   zgłoszenia do prawdziwego logu serwera SSH z Loghub
demo/              skrypt nagrania GIF (VHS)
infra/terraform/   S3, ECR, Lambda, IAM, Secrets Manager, budżet
DECISIONS.md       dlaczego tak, a nie inaczej
```

## Ograniczenia

- 60 przypadków dla klasyfikacji i 18 dla agenta to wciąż mało. Jeden przypadek to
  ok. 1,7 punktu procentowego, więc różnice rzędu 1-2 przypadków traktuję jako szum.
- Etykiety opisałem sam. Przy C02, C36 i C38 oba modele konsekwentnie „mylą się” tak samo,
  co bardziej wskazuje na moją etykietę niż na model. Nie poprawiałem ich po fakcie,
  bo to byłoby dopasowywanie zbioru do wyników. Potrzebna druga osoba do przeglądu.
- Większość danych jest syntetyczna. Prawdziwy log z Loghub to jeden system (SSH) i dwa
  zgłoszenia. Prawdziwe logi firmowe wymagałyby też anonimizacji przed wysłaniem do API.
- `get_service_status` to mock z pliku JSON, a nie prawdziwy monitoring.
- Lambda przetwarza do 50 incydentów z pliku w jednym wywołaniu. Przy dużych plikach
  trzeba by dzielić pracę (np. kolejka zadań w SQS albo Batch API).

## Co dalej

- Łączenie powiązanych incydentów (kilka alertów, jedna awaria).
- Prompt agenta v2, który wymaga dowodów wyjaśniających objaw, wymierzony w jedyny fałszywy trop,
  który Opus wciąż cytuje (sprawdzony na tym samym trudnym zbiorze przed zmianą).
- Wariant na Amazon Bedrock, żeby dane nie wychodziły poza konto AWS klienta.
- Batch API dla dużych plików (o połowę taniej, wynik w ciągu godzin zamiast sekund).

## Jak powstał ten projekt

Projekt zrobiłem w ramach rekrutacji Atos AI QUEST. Przy kodzie pracowałem z Claude jako
asystentem: decyzje, wybór rozwiązań, ewaluacja i wnioski są moje, a dużą część kodu
pisałem razem z modelem i sprawdzałem testami. Uzasadnienia najważniejszych wyborów
są w [DECISIONS.md](DECISIONS.md).

## Licencja

MIT, zobacz [LICENSE](LICENSE).
