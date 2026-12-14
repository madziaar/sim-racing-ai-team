# Sim Racing AI Team

Zespol AI do sim racingu. Cel: wlasny zespol, ktory czyta telemetrie z gry
i pracuje jak ekipa wyscigowa: inzynier, analityk, coach, pit team, inzynier
setupow.

Ten etap to **fundament**: odbiornik telemetrii z trzech gier, wspolny model
danych i liczenie sektorow. Nie ma tu UI, bazy danych ani modeli AI - swiadomie.

## Co jest teraz

```
telemetry/
  model.py       wspolny model ramki + zapis do CSV i JSONL
  f1_24.py       adapter F1 24 (UDP, format 2024, port 20777)
  gt7.py         adapter GT7 (UDP 33740, Salsa20, heartbeat na 33739)
  salsa20.py     szyfr GT7 w czystym Pythonie (bez zaleznosci)
  sectors.py     linie sektorow i liczenie czasow sektorow
  acc.py         adapter ACC (UDP Broadcasting, port 9000, tylko PC)
  receiver.py    program uruchamiajacy odbiornik
  race_analysis.py  analiza wyscigu: stinty, degradacja, paliwo, ERS, V-max
  section_delta.py  delta czasu co 50 m toru wzgledem najlepszego okrazenia
  live_delta.py  ta sama delta na zywo, ze strumienia UDP
  lap_filters.py flagi (zolta, SC, VSC) i filtr korka
  roles.py       cztery role zespolu: uwagi z liczbami i priorytetem
tests/
  test_adapters.py    F1 24 i ACC: prawdziwe pakiety bajt po bajcie
  test_gt7.py         GT7: pakiet zaszyfrowany tak jak gra, potem odczyt
  test_sectors.py     sektory: przypadek F1 24 i przypadek GT7 (linie 2D)
  test_monza_2026.py  dane z Monzy (1:25,000, sektory, paliwo, ERS) na parserze
  test_race_analysis.py  analiza wyscigu: stinty, degradacja, paliwo, JSON
  test_roles.py       role zespolu: liczby, priorytety, wyscig bez zjazdow
  test_section_delta.py  delta po odcinkach: interpolacja, strefa zwolnienia
  test_conditions.py  deszcz/sucho, regresja z paliwem, okno zjazdu
  test_live_delta.py  delta na zywo: strata, zysk, nowy wzorzec, sektory
  test_flags.py       flagi z gry, korek, --keep-traffic
  fixtures/monza_53_laps.csv  wyscig z Monzy w formacie CSV z Recorder
  fixtures/monza_mixed.csv    22 okrazenia: sucho, deszcz i probki co 300 m
docs/
  zrodla-danych.md  co realnie wysyla kazda gra, z offsetami i zrodlami
  gt7.md            GT7 krok po kroku: IP konsoli, heartbeat, sektory, diagnostyka
AGENTS.md          role zespolu, gotowe do uzycia w kolejnych czatach
```

## Szybki start

Bez zadnych zaleznosci - tylko Python 3.10+ (standardowa biblioteka).

### GT7 (PS4 / PS5)

1. Znajdz IP konsoli: Ustawienia -> Siec -> Status polaczenia -> Adres IPv4.
2. Wjedz na tor w grze (w menu nic nie przychodzi).
3. Uruchom:

```bash
python -m telemetry.receiver --game gt7 --ps4-ip 192.168.1.30
```

Program sam wysyla heartbeat co 1 s i odbiera dane ok. 60 razy na sekunde.
Szczegoly i diagnostyka: [docs/gt7.md](docs/gt7.md).

### F1 24 (PS4 albo PC)

1. W grze: **Settings -> Telemetry Settings**
   - UDP Telemetry: **On**
   - UDP IP Address: IP Twojego komputera (np. 192.168.1.20)
   - UDP Port: **20777**
   - UDP Send Rate: 20 Hz (albo 60 Hz)
   - UDP Format: **2024**
2. Na komputerze:

```bash
python -m telemetry.receiver --game f1 --port 20777
```

### ACC (tylko PC)

ACC na PS4 **nie ma telemetrii** - API wymaga pliku konfiguracyjnego na
komputerze z gra. Na PC:

1. Dokumenty/Assetto Corsa Competizione/Config/broadcasting.json z trescia
   {"updListenerPort": 9000, "connectionPassword": "", "commandPassword": ""}.
2. python -m telemetry.receiver --game acc --host 192.168.1.50 --port 9000

## Co dostajesz na wyjsciu

Dwa pliki na sesje, w katalogu data/:

- gt7_YYYYMMDD_HHMMSS.csv - jedna linia na probke, naglowek z nazwami kol,
- gt7_YYYYMMDD_HHMMSS.jsonl - to samo jako JSON, jedna linia na ramke.

Puste pole = gra tego nie wysyla. To jest wazne: nie zgadujemy brakow.

Przyklad wiersza CSV (F1 24):

```
f1_24,1797221474.11,192.168.1.30,12.5,287,0.85,0,-0.12,6,11400,4,12,1234.5,,,61234,83500,83500,2,28500,30000,2734,96;98;90;92,C3,6,42.5,8.4,24,37,0,1
```

Kolumny pos_x, pos_y, pos_z sa wypelniane tylko przez GT7.

## Analiza wyscigu

Po wyscigu podaj plik z `data/` (CSV albo JSONL) do analizy. Dostajesz raport
w terminalu: stinty, srednie i najlepsze czasy, degradacje, paliwo, ERS, V-max.

```bash
python -m telemetry.race_analysis data/f1_24_20261214_201500.csv
python -m telemetry.race_analysis data/f1_24_20261214_201500.jsonl --json raport.json
```

Przyklad na prawdziwych danych z Monzy (wyscig 53 okrazen):

```bash
python -m telemetry.race_analysis tests/fixtures/monza_53_laps.csv
```

Raport tekstowy zawiera: najlepsze okrazenie, srednia i mediane czystych
okrazen, sume czasow, V-max, paliwo (start, koniec, L/okr., zapas) i ERS.
`--json` zapisuje to samo jako JSON (z lista okrazen).

Raport ma tez sekcje "Odcinki": strata czasu co 50 m toru wzgledem najlepszego
okrazenia, z numerem okrazenia i suma na sektor. Odcinki licza sie tylko dla
probek z dystansem (20 Hz = 5-15 probek na odcinek) i tylko miedzy okrazeniami
w tych samych warunkach. Plik bez dystansu dostaje zdanie, czego brakuje.

Deszcz i sucho ida osobno: tempo, degradacja i okno zjazdu licza sie na
odcinku jednej pogody. Gdy stint miesza warunki, raport mowi o tym wprost
(okno liczone tylko z odcinka suchego).

Co to jest stint: okrazenia miedzy dwoma zjazdami do boxow. Zjazd rozpoznajemy
po nowym komplecie opon (wiek spada), innej mieszance albo tankowaniu. Okrazenie
zjazdowe i wyjazdowe nie wchodzi do sredniej i do degradacji.

Degradacja: regresja liniowa czasu okrazenia do wieku opony, w ms na okrazenie.

## Na zywo

Delta wzgledem najlepszego okrazenia w trakcie jazdy. Wzorcem jest pierwsze
okrazenie, a kazde szybsze samo go zastępuje.

Co zrobic, zeby podlaczyc PS4:

1. W grze: **Settings -> Telemetry Settings**: UDP Telemetry **On**,
   UDP IP Address = IP Twojego komputera (np. 192.168.1.20), UDP Port **20777**,
   UDP Send Rate **20 Hz**, UDP Format **2024**.
2. Komputer i konsola w tej samej sieci. Na komputerze:

```bash
python -m telemetry.receiver --game f1 --live-delta
```

3. Wjedz na tor i jedz przez okrazenie. Program wypisze co 50 m jedna linie:

```
[f1] delta na zywo: wzorcem jest pierwsze okrazenie, potem kazde szybsze
[delta] Brak wzorca: to okrazenie zostanie wzorcem. Krok 50 m.
[delta] -0.113 s @ 1900 m
[delta] -0.205 s @ 1950 m
[delta] +0.041 s @ 2100 m
[delta] Sektor 1: -0.320 s
[delta] Nowy wzorzec: 1:26.120 (bylo 1:27.480, -1.360 s)
```

Ujemna liczba znaczy strata, dodatnia zysk. Na koncu okrazenia dochodzi
podsumowanie po sektorach i komunikat o nowym wzorcu.

Bez `--live-delta` odbiornik dziala jak wczesniej: zapisuje CSV i JSONL.
Ten sam modul da sie uzyc w kodzie:

```python
from telemetry.live_delta import LiveDelta

live = LiveDelta()
for frame in frames:            # ramki z odbiornika
    for message in live.feed(frame):
        print(message.text)
```

## Role zespolu

Raport konczy sie sekcja "Zespol": cztery role czytaja te sama analize i mowia
po swojemu. Kazda uwaga ma priorytet (wysokie / srednie / niskie) i liczbe.

```bash
python3 -m telemetry.race_analysis tests/fixtures/monza_53_laps.csv
python3 -m telemetry.race_analysis data/f1_24_20261214_201500.csv --no-roles
python3 -m telemetry.race_analysis data/f1_24_20261214_201500.csv --json raport.json
```

| Rola | Co mowi |
|---|---|
| Inzynier wyscigowy | stinty, degradacja, paliwo, ERS, V-max |
| Coach | ktory sektor traci, ktore okrazenia odstawaja, spadek po zjezdzie |
| Pit team | koszt zjazdu, granica oplacalnosci (okno), za wczesnie / za pozno |
| Setup | kierunki zmian (docisk, poslizg, sektor) - tylko do recznego wpisania |

Sekcja jest domyslna; `--no-roles` ja wylacza. `--json` ma ten sam material
w kluczu `roles`.

Kazda rola to funkcja w `telemetry/roles.py`: dostaje dict z analizy i zwraca
liste uwag. Mozna jej uzyc bez CLI:

```python
from telemetry.race_analysis import analyse, read_frames
from telemetry.roles import pit_team

dane = analyse(read_frames("data/f1_24_20261214_201500.csv")).to_dict()
for uwaga in pit_team(dane):
    print(uwaga)
```

## Testy

```bash
python -m unittest discover -s tests -t . -v
```

132 testy. Buduja prawdziwe pakiety: F1 24 (1352/1285/1239/753 B), ACC
(rejestracja + REALTIME_CAR_UPDATE) i GT7 (296/316 B, zaszyfrowane Salsa20 tak
jak gra). Szyfr jest sprawdzony wektorem referencyjnym Salsa20. Analiza wyscigu
jest sprawdzona na fixture z Monzy (53 okrazenia, 3 stinty, paliwo 94,9 -> 2,8 L).
Nie potrzeba gry ani sieci.

## Sektory

GT7 nie wysyla czasow sektorow, F1 24 wysyla. Dlatego sektory liczymy
z polozenia auta, a wynik dla F1 24 porownujemy z czasami z pakietu - to test,
ze logika jest dobra (tests/test_sectors.py).

- F1 24: uklad sektorow powstaje sam z pakietu Session (F1UdpAdapter.layout()).
- GT7: linie sektorow dopisujesz w telemetry/sectors.py jako liste punktow
  (X, Z). Punktow szukasz z --dump-positions. Instrukcja: [docs/gt7.md](docs/gt7.md).

## Opcje odbiornika

| Opcja | Znaczenie |
|---|---|
| --game f1 / acc / gt7 | ktora gra |
| --port | port gry (20777 F1, 9000 ACC, 33740 GT7) |
| --bind | lokalny adres nasluchu, domyslnie 0.0.0.0 |
| --ps4-ip | (GT7) IP konsoli; domyslnie rozgloszenie |
| --packet a / b | (GT7) typ pakietu, domyslnie a |
| --heartbeat-ms | (GT7) co ile wysylac heartbeat, domyslnie 1000 |
| --track | (GT7) nazwa toru z sectors.py, zeby liczyc sektory |
| --dump-positions | (GT7) zapisz X/Z do wyznaczenia linii sektorow |
| --host | (ACC) IP komputera z gra |
| --local-port | (ACC) lokalny port UDP, 0 = automatycznie |
| --protocol | (ACC) wersja protokolu, domyslnie 4 |
| --password | (ACC) connectionPassword z pliku gry |
| --out | katalog na pliki, domyslnie data |
| --echo | wypisuj kazda ramke (domyslnie podsumowanie raz na sekunde) |
| --seconds | zatrzymaj po N sekundach, 0 = bez konca |

## Plan na kolejne kroki

1. **Linie sektorow GT7** dla twoich torow - z --dump-positions.
2. **GT7 pakiet C** (368 B) - typ nawierzchni per kolo i licznik czasu
   biezacego okrazenia z gry. To jedyne zrodlo prawdziwego czasu okrazenia
   w GT7.
3. **F1 24: wiecej danych** - Car Damage (10) dla zuzycia opon, Session History
   (11) dla historii okrazen.
4. **Warstwa analizy** - jest analiza wyscigu (`telemetry/race_analysis.py`).
   Nastepne: okrazenie referencyjne, delta na odcinku, wykrywanie blokad
   i uslizgu (potrzeba wiecej pol z pakietu).
5. **Role zespolu na zywych danych** - kazda rola z AGENTS.md dostaje
   podsumowanie z pliku i odpowiada w swoim formacie.
6. **Dopiero potem** UI, baza i modele.

## Zasady projektu

- Formatow pakietow nie zgadujemy. Kazde pole ma zrodlo w docs/zrodla-danych.md.
- Nowy format = najpierw dokumentacja, potem kod, potem test na prawdziwych
  bajtach.
- Puste pole znaczy "gra tego nie wysyla". Nie wypelniamy go.
