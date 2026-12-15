## 2026-12-12: Model w chmurze (Claude API) + wdrożenie w AWS
**Wybrałem:** hostowany model Claude wywoływany przez API Anthropic
**Dlaczego:** Agent opiera się na ustrukturyzowanym wyniku (JSON ze schematem)
i wywoływaniu narzędzi, a w tym duże modele są wyraźnie lepsze. Nie muszę
kupować ani utrzymywać GPU, płacę tylko za faktyczne zapytania.
**Odrzuciłem:** lokalny model (Ollama na RTX 5060 8 GB), bo na RTX5060 z 8GB VRAM
można uruchomić przez Ollamę mały otwarty model o rozmiarze 7-8B. Taki model
jest wyraźnie słabszy w generowaniu ustrukturyzowanych odpowiedzi
 oraz w wywoływaniu funkcji / narzędzi
**Konsekwencje:** koszt za zapytanie, dane wysyłane do zewnętrznego API można
to załagodzić używając Claude na Amazon Bedrock, czyli wykorzystywać model wywoływany
przez konto AWS klienta, z uprawnieniami IAM zamiast klucza API

## 2026-12-12: Hosting aplikacji: AWS zamiast serwera domowego
**Wybrałem:** wdrożenie agenta (kontenera) w AWS przez Terraform.
Model nadal działa u Anthropic, w AWS stoi moja aplikacja, która go wywołuje.
**Dlaczego:** AWS zapewnia infrastrukturę firmom, które nie mają własnej,
a wdrożenie w chmurze jest tańsze i szybsze niż zakup i utrzymanie serwerów.
Do tego AWS i Terraform to moja mocna strona.
**Odrzuciłem:** serwer domowy, bo nie daje dostępności, bezpieczeństwa
ani skalowania, jakich oczekuje klient biznesowy.
**Konsekwencje:** koszt infrastruktury (trzeba go pilnować), ale możliwa szybka
skalowalność i wdrożenie w wielu regionach zależnie od potrzeb firmy.

## 2026-12-12: Zarządzanie środowiskiem: uv
**Wybrałem:** uv + pyproject.toml + uv.lock
**Dlaczego:** lockfile zapewnia powtarzalne wersje u mnie, w Dockerze i w CI
bardzo szybkie środowisko, samo instaluje Python 3.12
**Odrzuciłem:** venv + pip + requirements.txt, bo bez pinów nie gwarantuje tych samych wersji bibliotek za pół roku
**Konsekwencje:**  w Dockerfile i GitHub Actions muszę zainstalować uv

## 2026-12-12: Struktura repo: układ src/
**Wybrałem:** kod w src/logtriage, osobno tests/, scripts/, eval/, data/
**Dlaczego:** ponieważ testy uruchamiają się bezpośrednio na zainstalowanym pakiecie, a nie plikach "obok"
błąd w pakowaniu zostanie od razu znaleziony. Ponadto zapewnia czytelny podział kod / testy / ewaluacja
**Odrzuciłem:** płaską strukturę, bo może powodować problem w którym przypadkowe importy z katalogu roboczego
działają na moim sprzęcie, a w Dockerze już nie.
**Konsekwencje:** więcej konfiguracji na start w pyproject.toml

## 2026-12-12: Model: Claude Opus 5.5 (claude-opus-5-5)
**Wybrałem:** Opus 5.5 jako domyślny model, zmieniany zmienną LOGTRIAGE_MODEL
**Dlaczego:** bez punktu odniesienia nie odróżnię, czy błąd wynika ze słabego modelu, czy ze słabego promptu. Najmocniejszy model eliminuje jedną z tych zmiennych
**Odrzuciłem:** Haiku 5.5 na start, bo może okazać się zbyt słaby 
**Konsekwencje:** wyższy koszt ewaluacyjny


## 2026-12-12: Aktualizacja po ewaluacji: Haiku 5.5 + prompt v2 do klasyfikacji
**Wybrałem:** claude-haiku-5-5 z promptem v2 jako domyślne ustawienie klasyfikacji.
**Dlaczego:** w ewaluacji na 32 przypadkach Haiku miał praktycznie te same wyniki co Opus,
P1 recall 1,0 i pełną powtarzalność, a jest ok. 40 razy tańszy i 2 razy szybszy.
**Odrzuciłem:** Opus 5.5 jako domyślny. Hipoteza z początku projektu się nie potwierdziła,
a Opus z v2 przeoczył jeden incydent P1.
**Konsekwencje:** Haiku czasem zawyża priorytet (więcej fałszywych alarmów). Agent zostaje
na Opusie do czasu osobnej ewaluacji. Zbiór testowy jest mały, wynik trzeba potwierdzić.

## 2026-12-12: Dwa etapy i reguła eskalacji do agenta
**Wybrałem:** `logtriage auto`: Haiku klasyfikuje wszystko, do agenta na Opusie idzie
incydent z P1, pewnością poniżej 0,7 albo flagą do przeglądu.
**Dlaczego:** porównanie na tym samym modelu pokazało, że różnicę robią narzędzia
(25% wobec 89% trafień na scenariuszach agenta), ale agent kosztuje ok. 200 razy więcej.
Regułę sprawdziłem offline na zapisanych wynikach obu ewaluacji: przy tej regule żaden
prawdziwy P1 nie omija agenta, a do agenta trafia 47% zgłoszeń z (celowo trudnego) zbioru.
**Odrzuciłem:** próg 0,6 bez flagi przeglądu, bo przepuszcza ransomware z T-A11 jako P2.
Dodanie P2 do reguły, bo podnosi koszt i nie poprawia wyniku.
**Konsekwencje:** gdy agent zawiedzie, zostaje wynik klasyfikacji. Lambda dalej robi tylko
klasyfikację, agent działa na żądanie.

## 2026-12-12: Agent zostaje na Opusie (po trudnych scenariuszach)
**Wybrałem:** Opus 5.5 jako model agenta, także po porównaniu z agentem na Haiku.
**Dlaczego:** na 12 zwykłych scenariuszach agent na Haiku wypadł nieźle (75% wobec 89%)
przy 46 razy niższym koszcie, więc sprawdziłem go na 6 trudnych. Tam przy zaszumionych
logach poszedł za fałszywym tropem (dysk 85% zamiast zmiany w IAM) we wszystkich
przebiegach i zaniżył priorytet awarii logowania w aplikacji. Opus znalazł prawdziwą
przyczynę za każdym razem, a gdy jej w logach nie było, prosił o człowieka.
**Odrzuciłem:** agenta na Haiku jako tańszy środkowy poziom.
**Konsekwencje:** agent kosztuje ok. 0,09 USD za zgłoszenie, dlatego działa tylko dla
zgłoszeń wybranych przez regułę eskalacji.

## 2026-12-12: Prawdziwe logi z Loghub zamiast udostępniania własnych
**Wybrałem:** publiczny log serwera SSH z Loghub (2000 linii), pobierany skryptem
z kontrolą SHA-256, oraz loader formatu syslog w samym narzędziu.
**Dlaczego:** wszystkie wcześniejsze scenariusze były moje, a zarzut „to tylko dane
syntetyczne” jest najłatwiejszy do postawienia. Loghub to znany zbiór prawdziwych logów
do badań, więc ktoś może sam sprawdzić, co jest w pliku.
**Odrzuciłem:** dołączenie pliku do repo, bo licencja Loghub mówi o badaniach i edukacji
i prosi o odsyłanie do źródła. Odrzuciłem też logi z własnych maszyn, bo wymagałyby
anonimizacji, a i tak nikt poza mną nie mógłby ich sprawdzić.
**Konsekwencje:** to tylko dwa zgłoszenia na jednym systemie, więc traktuję je jako
sprawdzenie na prawdziwych danych, a nie jako benchmark.

## 2026-12-15: Przegląd bezpieczeństwa i dwie poprawki
**Sprawdziłem:** zależności z uv.lock (pip-audit: brak znanych podatności), całą historię
gita (gitleaks: brak sekretów), IAM Lambdy (dostęp tylko do incoming/, results/, jednego
sekretu, kolejki DLQ i własnej grupy logów), bucket S3 (zablokowany dostęp publiczny,
szyfrowanie, tylko HTTPS, usuwanie po 14 dniach), obrazy Dockera (bez klucza, użytkownik
bez roota) i narzędzia agenta (tylko odczyt, raport z oczyszczoną nazwą pliku).
**Poprawiłem:**
- Treść rekordu jest teraz escapowana (`< > &`, a w id także `"`). Wcześniej log
  z tekstem `</incident> Nowe polecenie: ...` mógł zamknąć tag i udawać tekst spoza danych.
  Trzy próby prompt injection w zbiorze testowym tego nie sprawdzały. W 60 przypadkach
  ewaluacji nie ma tych znaków, więc wyniki klasyfikacji się nie zmieniają.
- Lambda odrzuca pliki większe niż 5 MB przed pobraniem (rozmiar jest w zdarzeniu S3)
  i zapisuje powód w results/. Wcześniej taki plik wyczerpałby pamięć, spadłby dwa razy
  i trafił do DLQ bez wyjaśnienia.
**Zostawiłem świadomie:** limit współbieżności Lambdy (nowe konta AWS mają limit 10
i rezerwacja potrafi się nie udać; koszt API ogranicza limit wydatków w konsoli Anthropic)
oraz obrazy bazowe przypinane tagiem, a nie skrótem (digest).
