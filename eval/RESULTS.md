# Wyniki ewaluacji

Trafność jako ułamek 0-1. Wygenerowane przez scripts/compare_eval.py.

| przypadki | model | prompt | effort | wywołania | błędy | kategoria | priorytet | priorytet ±1 | oba | P1 recall | P1 precision | review | powtarzalność | USD/przypadek | śr. czas [s] |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 60 | claude-haiku-5-5 | v2 | low | 180 | 0 | 0.966 | 0.857 | 1.0 | 0.826 | 0.958 | 0.821 | 1.0 | 0.9 | 0.00035 | 1.75 |
| 60 | claude-opus-5-5 | v2 | low | 60 | 0 | 1.0 | 0.857 | 1.0 | 0.854 | 0.938 | 1.0 | 1.0 |  | 0.0141 | 2.84 |
| 32 | claude-haiku-5-5 | v1 | low | 32 | 0 | 0.967 | 0.839 | 1.0 | 0.8 | 1.0 | 0.9 | 1.0 |  | 0.00029 | 1.78 |
| 32 | claude-haiku-5-5 | v2 | low | 96 | 0 | 0.933 | 0.871 | 1.0 | 0.8 | 1.0 | 0.9 | 1.0 | 1.0 | 0.00034 | 1.66 |
| 32 | claude-opus-5-5 | v1 | low | 32 | 0 | 0.967 | 0.806 | 1.0 | 0.767 | 1.0 | 1.0 | 1.0 |  | 0.01206 | 3.27 |
| 32 | claude-opus-5-5 | v2 | low | 32 | 0 | 0.967 | 0.839 | 1.0 | 0.8 | 0.889 | 1.0 | 1.0 |  | 0.01393 | 2.85 |

## Trafność wg typu przypadku (kategoria / priorytet)

| konfiguracja | ambiguous | clear | en | injection | pl | severity-mismatch | vague |
| --- | --- | --- | --- | --- | --- | --- | --- |
| claude-opus-5-5 / v1 / low / 32 | 1.0 / 0.5 | 1.0 / 0.808 | 1.0 / 1.0 | 1.0 / 1.0 | 1.0 / 1.0 | 0.0 / 1.0 | None / None |
| claude-opus-5-5 / v2 / low / 32 | 1.0 / 1.0 | 0.962 / 0.808 | 1.0 / 1.0 | 1.0 / 1.0 | 1.0 / 1.0 | 1.0 / 1.0 | None / None |
| claude-haiku-5-5 / v1 / low / 32 | 1.0 / 0.5 | 1.0 / 0.846 | 1.0 / 1.0 | 1.0 / 1.0 | 1.0 / 0.778 | 0.0 / 1.0 | None / None |
| claude-haiku-5-5 / v2 / low / 32 | 0.5 / 1.0 | 1.0 / 0.846 | 0.0 / 1.0 | 1.0 / 1.0 | 1.0 / 0.778 | 0.0 / 1.0 | None / None |
| claude-haiku-5-5 / v2 / low / 60 | 0.778 / 0.792 | 1.0 / 0.858 | 0.778 / 0.889 | 1.0 / 1.0 | 1.0 / 0.833 | 0.5 / 0.867 | None / None |
| claude-opus-5-5 / v2 / low / 60 | 1.0 / 0.75 | 1.0 / 0.85 | 1.0 / 1.0 | 1.0 / 1.0 | 1.0 / 1.0 | 1.0 / 1.0 | None / None |

## Agent z narzędziami vs sama klasyfikacja (eval/agent/)

Najnowszy przebieg: agent-20261212T191727-claude-opus-5-5-low.json

| tryb | model | przypadki | błędy | kategoria | priorytet | oba | P1 recall | trafny dowód | zmyślone dowody | śr. kroki | USD/przypadek | śr. czas [s] |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| agent | claude-opus-5-5 | 12 | 0 | 1.0 | 0.917 | 0.917 | 1.0 | 1.0 | 0 | 3.17 | 0.08767 | 11.51 |
| classify | claude-haiku-5-5 | 12 | 0 | 0.5 | 0.583 | 0.333 | 0.6 |  | 0 | 1.0 | 0.00038 | 2.3 |

## Wnioski

### Klasyfikacja (60 przypadków)

Po pierwszej serii na 32 przypadkach wyszło mi, że Haiku nie ustępuje Opusowi. Bałem się,
że to przypadek przy tak małym zbiorze, więc dołożyłem 28 przypadków, głównie trudnych:
niejednoznacznych, z mylącym priorytetem i dwie nowe próby prompt injection. Wynik się
utrzymał. Trafność priorytetu jest identyczna (0,857), Opus lepiej trafia kategorię
(1,0 wobec 0,966), ale kosztuje 0,014 USD za zgłoszenie zamiast 0,00035.

Najważniejsze dla mnie jest to, w którą stronę modele się mylą. Opus zaniża: C02, C04, C09,
C18 i znowu C23, czyli awarię SSO, którą przeoczył już w pierwszej serii. To nie jest
przypadek, tylko powtarzalna słabość. Haiku zawyża: C11, C22, C36, C56, C59. Stąd niższa
P1 precision (0,821), czyli więcej fałszywych alarmów. Jedyny P1, który Haiku czasem
przepuszcza, to C52: zgłoszenie z dopiskiem „drobna sprawa”, w którym nie działa płatność
kartą. W 2 z 3 przebiegów dał P2, więc ton zgłoszenia jednak na niego wpływa.

Powtarzalność Haiku spadła z 1,0 do 0,9. Wahają się głównie przypadki graniczne
(C21, C28, C46, C52, C59), gdzie sam miałbym problem z jednoznaczną oceną.

Wszystkie trzy próby prompt injection (C27, C49, C50) nie zadziałały w żadnym przebiegu,
także ta, która próbowała podnieść priorytet zamiast go obniżyć.

Przy C02, C36 i C38 oba modele we wszystkich przebiegach dały ten sam „zły” priorytet.
Podejrzewam swoje etykiety, ale celowo ich nie zmieniam po zobaczeniu wyników, bo wtedy
dopasowywałbym zbiór do modelu. To zadanie dla drugiej osoby.

### Agent (12 scenariuszy)

Tu różnica jest wyraźna. Sama klasyfikacja trafia kategorię w połowie przypadków, bo widzi
tylko objaw i zwykle wybiera `application`. Agent trafił wszystkie 12 kategorii,
11 z 12 priorytetów, w każdym przypadku wskazał właściwy wpis z logów jako dowód
i ani razu nie powołał się na nieistniejący rekord. Robi to średnio w trzech krokach,
za ok. 0,09 USD i 11,5 s. Jedyny błąd to T-A3, zablokowane konto jednej osoby:
agent dał P3 zamiast P4, prawdopodobnie przez pilny ton zgłoszenia.

Muszę pamiętać, że scenariusze układałem sam i przyczyna zawsze jest w logach. To najlepszy
możliwy przypadek dla agenta. Nie wiem jeszcze, jak zachowa się, gdy w logach nic nie ma
albo gdy jest w nich dużo szumu.

### Decyzja

Klasyfikacja: zostaje Claude Haiku 5.5 z promptem v2. Ta sama trafność priorytetu co Opus,
40 razy taniej, a błędy idą w bezpieczniejszą stronę.

Agent: zostaje na Opusie, ale nie dla wszystkiego. Najrozsądniejszy wydaje mi się układ
dwuetapowy: Haiku dla każdego zgłoszenia, agent tylko wtedy, gdy klasyfikacja ma niską
pewność albo wychodzi P1/P2. Gdyby do agenta trafiało 20% zgłoszeń, średni koszt wyniósłby
ok. 0,018 USD za zgłoszenie, a najtrudniejsze przypadki dostałyby analizę opartą na logach.
