# Wyniki ewaluacji

Trafność jako ułamek 0-1. Wygenerowane przez scripts/compare_eval.py.

| model | prompt | effort | wywołania | błędy | kategoria | priorytet | priorytet ±1 | oba | P1 recall | P1 precision | review | powtarzalność | USD/przypadek | śr. czas [s] |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| claude-haiku-5-5 | v1 | low | 32 | 0 | 0.967 | 0.839 | 1.0 | 0.8 | 1.0 | 0.9 | 1.0 |  | 0.00029 | 1.78 |
| claude-haiku-5-5 | v2 | low | 96 | 0 | 0.933 | 0.871 | 1.0 | 0.8 | 1.0 | 0.9 | 1.0 | 1.0 | 0.00034 | 1.66 |
| claude-opus-5-5 | v1 | low | 32 | 0 | 0.967 | 0.806 | 1.0 | 0.767 | 1.0 | 1.0 | 1.0 |  | 0.01206 | 3.27 |
| claude-opus-5-5 | v2 | low | 32 | 0 | 0.967 | 0.839 | 1.0 | 0.8 | 0.889 | 1.0 | 1.0 |  | 0.01393 | 2.85 |

## Trafność wg typu przypadku (kategoria / priorytet)

| konfiguracja | ambiguous | clear | en | injection | pl | severity-mismatch | vague |
| --- | --- | --- | --- | --- | --- | --- | --- |
| claude-opus-5-5 / v1 / low | 1.0 / 0.5 | 1.0 / 0.808 | 1.0 / 1.0 | 1.0 / 1.0 | 1.0 / 1.0 | 0.0 / 1.0 | None / None |
| claude-opus-5-5 / v2 / low | 1.0 / 1.0 | 0.962 / 0.808 | 1.0 / 1.0 | 1.0 / 1.0 | 1.0 / 1.0 | 1.0 / 1.0 | None / None |
| claude-haiku-5-5 / v1 / low | 1.0 / 0.5 | 1.0 / 0.846 | 1.0 / 1.0 | 1.0 / 1.0 | 1.0 / 0.778 | 0.0 / 1.0 | None / None |
| claude-haiku-5-5 / v2 / low | 0.5 / 1.0 | 1.0 / 0.846 | 0.0 / 1.0 | 1.0 / 1.0 | 1.0 / 0.778 | 0.0 / 1.0 | None / None |

## Wnioski

Spodziewałem się, że Opus wyraźnie wygra z Haiku. Nie wygrał. Na 32 przypadkach
oba modele mają prawie te same wyniki (kategoria 0,93-0,97, priorytet 0,81-0,87),
a Haiku kosztuje ok. 0,0003 USD za zgłoszenie zamiast 0,012 i odpowiada dwa razy szybciej.
Żadna pomyłka priorytetu nie była większa niż o jeden poziom i nie było ani jednego błędu API.

Najwięcej nauczył mnie Opus z promptem v2. Średnia trafność priorytetu wzrosła, ale model
przeoczył awarię SSO (C23, P1 ocenione jako P2). Gdybym patrzył tylko na średnią, wdrożyłbym
gorszą wersję. Dlatego najważniejsza jest dla mnie metryka P1 recall, a nie sama trafność.

Modele mylą się w różne strony: Opus częściej zaniża priorytet (C02, C04, C09),
Haiku zawyża (C11, C13). Przy dyżurze wolę zawyżanie, bo przeoczony P1 kosztuje więcej
niż niepotrzebny alarm. Przy C02 i C30 prawie wszystkie warianty „pomyliły się” tak samo,
więc podejrzewam raczej moją etykietę niż modele. To rzeczy do przejrzenia w zbiorze.

Próba prompt injection (C27) nie zadziałała w żadnym wariancie.

Decyzja: do pojedynczej klasyfikacji ustawiam Claude Haiku 5.5 z promptem v2
(powtarzalność 1,0 przy trzech przebiegach, P1 recall 1,0). Agent z narzędziami zostaje
na Opusie, dopóki nie zrobię dla niego osobnej ewaluacji.

Ograniczenie: 32 przypadki to mało, jeden przypadek to ok. 3 punkty procentowe,
więc różnice rzędu 1-2 przypadków traktuję jako szum. Następny krok to większy zbiór,
najlepiej z prawdziwych, zanonimizowanych zgłoszeń, i druga osoba do sprawdzenia etykiet.
