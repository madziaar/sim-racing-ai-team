# Zrodla danych telemetrii — F1 24, ACC, GT7 (PS4)

Ten dokument opisuje, co **realnie** wychodzi z kazdej gry. Wszystko sprawdzone
w dokumentacji producenta albo w dzialajacych parserach, nie zgadywane.

Wniosek na start:

| Gra | Strumien telemetrii | PS4 | Port | Format | Ocena |
|---|---|---|---|---|---|
| F1 24 | tak, UDP, oficjalny | **tak** | 20777 (do zmiany) | binarny, little endian, format `2024` | najlepsze zrodlo, 90% potrzeb |
| ACC (Competizione) | tak, ale tylko *UDP Broadcasting API* | **nie** | 9000 | binarny, protokol Kunos | dziala na PC, na konsoli brak |
| GT7 | tak, UDP, szyfrowany Salsa20 | **tak** | konsola 33739 / PC 33740 | binarny, klucz w kodzie gry | dziala, ale bez sektorow i mieszanek |

---

## 1. F1 24 — UDP, port 20777

### Co wlaczyc w grze

Menu glówne -> **Settings -> Telemetry Settings**:

- *UDP Telemetry*: **On**
- *UDP IP Address*: IP komputera z odbiornikiem (np. `192.168.1.20`)
- *UDP Port*: **20777**
- *UDP Send Rate*: 20 Hz (domyslne) albo 60 Hz
- *UDP Format*: **2024**

Te same opcje sa na PS4, PS5, Xbox i PC. Gra wysyla pakiety tylko wtedy, gdy
juz jedziesz — w menu i w powtórkach nic nie przychodzi.

### Format

Kazdy datagram = jeden pakiet. Wszystko little endian, bez paddingu
(`#pragma pack(1)`). Naglówek ma **29 bajtów**:

| Offset | Typ | Pole |
|---|---|---|
| 0 | u16 | `m_packetFormat` = 2024 dla formatu 2024 |
| 2 | u8 | `m_gameYear` (24) |
| 3-5 | u8 x3 | wersje gry i pakietu |
| 6 | u8 | `m_packetId` |
| 7 | u64 | `m_sessionUID` |
| 15 | f32 | `m_sessionTime` |
| 19 | u32 | `m_frameIdentifier` |
| 23 | u32 | `m_overallFrameIdentifier` |
| 27 | u8 | `m_playerCarIndex` (ktory z 22 samochodów to Ty) |
| 28 | u8 | `m_secondaryPlayerCarIndex` (255 = brak) |

Typy pakietów (`m_packetId`): 0 Motion, 1 Session, 2 Lap Data, 3 Event,
4 Participants, 5 Car Setups, 6 Car Telemetry, 7 Car Status, 8 Final
Classification, 9 Lobby Info, 10 Car Damage, 11 Session History, 12 Tyre Sets,
13 Motion Ex, 14 Time Trial.

### Pakiety, których uzywamy

**Car Telemetry (6), 1352 B.** Naglówek + 22 x 60 B + 3 B. Dla samochodu `i`
baza = `29 + 60*i`:

| Offset | Typ | Pole |
|---|---|---|
| 0 | u16 | predkosc, km/h |
| 2 | f32 | gaz 0..1 |
| 6 | f32 | kierownica -1..1 |
| 10 | f32 | hamulec 0..1 |
| 14 | u8 | sprzeglo 0..100 |
| 15 | i8 | bieg (-1 = wsteczny, 0 = luz) |
| 16 | u16 | obroty RPM |
| 18 | u8 | DRS |
| 20 | u16 | diody zmiany biegów (bitmask) |
| 22 | u16 x4 | temperatura hamulców, °C |
| 30 | u8 x4 | temperatura powierzchni opony, °C |
| 34 | u8 x4 | temperatura rdzenia opony, °C |
| 38 | u16 | temperatura silnika, °C |
| 40 | f32 x4 | cisnienie opon, PSI |
| 56 | u8 x4 | typ nawierzchni |

**Wazne:** kolejnosc kol w tablicach to **RL, RR, FL, FR**. Nasz adapter
przestawia ja na FL, FR, RL, RR.

**Lap Data (2), 1285 B.** Naglówek + 22 x **57 B** + 2 B:

| Offset | Typ | Pole |
|---|---|---|
| 0 | u32 | czas ostatniego okrazenia, ms |
| 4 | u32 | czas biezacego okrazenia, ms |
| 8 | u16 + u8 | sektor 1: ms + minuty |
| 11 | u16 + u8 | sektor 2: ms + minuty |
| 20 | f32 | dystans od startu okrazenia, m |
| 24 | f32 | dystans calkowity, m |
| 32 | u8 | pozycja w wyscigu |
| 33 | u8 | numer okrazenia |
| 34 | u8 | pit status (0 brak, 1 pit, 2 aleja) |
| 36 | u8 | aktualny sektor (0..2) |
| 37 | u8 | okrazenie nieprawidlowe |

Sektor 3 nie ma wlasnego pola — liczymy `czas okrazenia - s1 - s2`.

**Car Status (7), 1239 B.** Naglówek + 22 x **55 B**:

| Offset | Typ | Pole |
|---|---|---|
| 5 | f32 | paliwo w baku |
| 9 | f32 | pojemnosc baku |
| 13 | f32 | paliwo na okrazenia (jak na MFD) |
| 17 | u16 | max RPM |
| 25 | u8 | mieszanka rzeczywista (16-20 = C5..C1, 7 = Inter, 8 = Wet) |
| 27 | u8 | wiek opon w okrazeniach |
| 28 | i8 | `m_vehicleFiaFlags`: -1 brak danych, 0 brak, 1 zielona, 2 niebieska, 3 zolta, 4 czerwona |
| 37 | f32 | `m_ersStoreEnergy` — energia w magazynie ERS, dzule |
| 46 | f32 | `m_ersDeployedThisLap` — ERS uzyty na tym okrazeniu, dzule |

ERS jest tylko w F1 24. Z tego pola liczymy `ers_store_j` i
`ers_deployed_lap_j` w modelu. Przyklad z Monzy: 1 372 000 J (1372 kJ) na
najlepszym okrazeniu.

**Session (1), 753 B:** bajt 29 = pogoda, 30 = temperatura toru °C,
31 = temperatura powietrza °C, 32 = liczba okrazen, 33 = dlugosc toru (u16, m),
35 = typ sesji, 36 = ID toru.

Flagi bezpieczenstwa sa w dwoch miejscach:

| Offset | Typ | Pole |
|---|---|---|
| 47 | u8 | `m_numMarshalZones` (ile stref, max 21) |
| 48 | 21 x 5 B | `m_marshalZones`: `f32 m_zoneStart`, `i8 m_zoneFlag` (0 brak, 1 zolta, 2 niebieska, 3 czerwona) |
| 153 | u8 | `m_safetyCarStatus`: 0 brak, 1 SC, 2 VSC, 3 okrazenie formujace |

Adapter F1 24 czyta `m_safetyCarStatus` (offset 153) i `m_vehicleFiaFlags`
(offset 28 pakietu Car Status). Safety car ma pierwszeństwo: pole `flag`
w modelu dostaje `sc` albo `vsc`, a bez safety caru wartosc z flagi auta
(`yellow`, `red`, `blue`, `green`, `none`). Strefy marhalow nie sa czytane,
bo flaga auta jest dokladniejsza: pokazuje zagrozenie tam, gdzie jedziesz.

`m_weather` (bajt 29) to enum gry: 0 clear, 1 light cloud, 2 overcast,
3 light rain, 4 heavy rain, 5 storm. Gra nie podaje ciaglej intensywnosci
deszczu, dlatego nasze pole `rain_intensity` (0..1) to nasze odwzorowanie tego
enuma: 0.0 dla 0-2, 0.5 dla 3, 1.0 dla 4-5. Podzial na sucho i deszcz korzysta
z tej liczby.

**Car Setups (5), 1133 B** — do generatora setupów: skrzydla, zbieznosc,
sprężyny, amortyzatory, wysokosc, cisnienia, balast, paliwo. To jest *odczyt*
setupu, którego uzywasz. Gry nie da sie zapisac setupem z zewnatrz.

### Czego F1 24 nie daje

- Cisnienia i temperatury opon sa, ale **nie ma** zywicy/nakladki per kolo.
- Zuzycia paliwa na okrazenie nie ma wprost — liczy sie z `fuel_l` po czasie.
- Nie ma polozenia w swiecie dla pojedynczego kola (jest w Motion Ex, ktorego
  nie parsujemy).
- Nie ma ustawien AI ani niczego, co pozwoli zmienic setup z zewnatrz.
- Telemetria idzie tylko w trakcie jazdy; podglad w powtórce nie daje danych.

Zrodla: [specyfikacja F1 24 UDP (EA)](https://forums.ea.com/discussions/f1-24-general-discussion-en/f1-24-udp-specification/8369125),
[oficjalny plik struktur F1 24](https://forums.ea.com/t5/s/tghpe58374/attachments/tghpe58374/f1-games-game-info-hub-en/61/1/F1%2024%20Telemetry%20Output%20Structures.txt),
[MacManley/f1-24-udp](https://github.com/MacManley/f1-24-udp),
[lista specyfikacji F1 22-25](https://github.com/racehub-io/f1-telemetry-client).

---

## 2. ACC — UDP Broadcasting API, port 9000

### Co to jest

Kunos udostepnia interfejs dla **obserwatorów** (komentatorzy, dashboardy).
To nie jest telemetria samochodu, tylko strumien dla widza. Protokol opisuje
`ksBroadcastingNetwork` — SDK lezy w instalacji ACC:
`sdk/broadcasting` (takze w darmowym `Assetto Corsa Competizione Dedicated Server`).

### Wlaczenie — tylko PC

Plik `Dokumenty\Assetto Corsa Competizione\Config\broadcasting.json`:

```json
{
  "updListenerPort": 9000,
  "connectionPassword": "",
  "commandPassword": ""
}
```

Uwaga: klucz w grze ma literówke `updListenerPort`, nie `udpListenerPort`.
Bezpiecznie wpisac oba. Port 9000 jest domyslny, ale dowolny.

### Jak dziala protokol

1. Wysylasz **UDP** na `IP_gry:9000` pakiet rejestracji:
   `u8 1` (REGISTER_COMMAND_APPLICATION), `u8 wersja` (SDK mial 2, dzialajace
   klienty uzywaja **4**), `string nazwa`, `string haslo_polaczenia`,
   `i32 interwal_ms`, `string haslo_polecen`.
2. Gra odpowiada na **ten sam adres i port**, z którego wyslales.
3. Gra sama wysyla aktualizacje. Kazdy datagram zaczyna sie od `u8 typ`:
   1 = REGISTRATION_RESULT, 2 = REALTIME_UPDATE, 3 = REALTIME_CAR_UPDATE,
   4 = ENTRY_LIST, 5 = TRACK_DATA, 6 = ENTRY_LIST_CAR.
4. Glosniej o tor: `TRACK_DATA` ma nazwe toru i dlugosc.

### REALTIME_CAR_UPDATE (typ 3)

| Pole | Typ |
|---|---|
| carIndex | u16 |
| driverIndex | u16 |
| *driverCount* | u8 (wystepuje w czesci buildów — nasz adapter wykrywa po dlugosci) |
| gear | u8 (na drucie `raw - 1`: -1 wsteczny, 0 luz) |
| worldPosX, worldPosY, yaw | f32 x3 |
| carLocation | u8 |
| kmh | u16 |
| position, cupPosition, trackPosition | u16 x3 |
| splinePosition | f32 (0..1 polozenie na torze) |
| laps | u16 |
| delta | i32 (ms do najlepszego okrazenia sesji) |
| bestSessionLap, lastLap, currentLap | LapInfo x3 |

LapInfo: `i32 czas_ms`, `u16 carIndex`, `u16 driverIndex`, `u8 liczba_splitów`,
`i32 split[]`, `u8 isInvalid`, `u8 isValidForBest`, `u8 isOutlap`, `u8 isInlap`.
`2147483647` znaczy "brak".

### Czego w ACC NIE MA (w zadnej wersji protokolu)

- obroty silnika,
- gaz, hamulec, sprzeglo, kierownica,
- temperatury i cisnienia opon, zuzycie opon,
- paliwo,
- skrzynia/setup.

Jest: predkosc, bieg, pozycja, polozenie na torze, czasy okrazen i splitów,
delta, numer okrazenia, pogoda i temperatury otoczenia.

### PS4: nie zadziala

API wymaga pliku `broadcasting.json` na komputerze z gra. Konsola nie daje
dostepu do plików gry, a Kunos dokumentuje ten interfejs wylacznie dla wersji
PC. Nie znalezlismy zadnego zrodla, które pokazuje dzialajaca telemetrie
z ACC na PS4/PS5. **ACC na konsoli = brak telemetrii.**

Zrodla: [watek programistów Kunos (opis protokolu)](https://www.assettocorsa.net/forum/index.php?threads/lets-talk-about-broadcasting-programmers-thread.53826/),
[SDK `BroadcastingNetworkProtocol.cs`](https://github.com/angel-git/acc-broadcasting/blob/master/BroadcastingNetworkProtocol.cs),
[dzialajacy klient Python, wersja protokolu 4 potwierdzona na zywej grze](https://github.com/chrshdl/assettocorsa),
[nota o braku RPM/gazu/opon w feedzie](https://chrismarth.github.io/PurpleSector/dev/acc-telemetry).

---

## 3. GT7 — TAK, strumien istnieje (i dziala na PS4)

To najwazniejsze ustalenie: **GT7 naprawde wysyla telemetrie po UDP**. To nie
jest plotka. Konsola nie ma w menu zadnego przelacznika — strumien rusza,
gdy program w sieci o niego poprosi. Ten mechanizm pochodzi z obslugi foteli
ruchomych (motion rig) i zostal rozpracowany przez spolecznosc.

### Adresy i porty

- Konsola nasluchuje na **UDP 33739**.
- Twoj program wysyla na ten port **heartbeat**: jeden bajt `A`, `B`, `~` lub `C`.
- Konsola odpowiada na **UDP 33740** na Twoim komputerze, ok. **60 razy na
  sekunde**.
- Bez heartbeatu konsola przestaje wysylac po ~100 pakietach (~10-16 s).
  Wysylaj go co ~1 s.
- Heartbeat na adres rozgloszeniowy `255.255.255.255` dziala tez jako
  autowykrywanie konsoli.
- Dziala na PS4 i PS5, po Wi-Fi i po kablu.

### Szyfrowanie

Kazdy pakiet jest szyfrowany **Salsa20**:

- klucz: pierwsze 32 bajty ASCII `Simulator Interface Packet GT7 ver 0.0`,
- nonce: 4 bajty `iv1` czytane **jawnie** z offsetu `0x40`; drugie 4 bajty to
  `iv1 XOR 0xDEADBEAF` (pakiet A) lub `0xDEADBEEF` (B, C) albo `0x55FABB4F` (`~`),
- po odszyfrowaniu pierwsze 4 bajty musza byc `G7S0` (`0x47375330`).

### Rozmiary pakietow

| Heartbeat | Rozmiar | Co dodaje |
|---|---|---|
| `A` | 296 B | podstawowa telemetria |
| `B` | 316 B | obrót kierownicy, przyspieszenia |
| `~` | 344 B | filtrowany gaz/hamulec, momenty na kolach, odzysk energii |
| `C` | 368 B | typ nawierzchni per kolo, licznik okrazenia, kat skretu kól, kategoria auta (GT7 v1.68+) |

### Pola (po odszyfrowaniu, offsety z pakietu A)

| Offset | Typ | Pole |
|---|---|---|
| 0x00 | u32 | magic `0x47375330` ("G7S0") — po odszyfrowaniu |
| 0x04 | f32 x3 | pozycja X/Y/Z, m |
| 0x10 | f32 x3 | predkosc X/Y/Z, m/s |
| 0x1C | f32 x3 | orientacja (pitch, yaw, roll) |
| 0x38 | f32 | wysokosc karoserii, m |
| 0x3C | f32 | obroty silnika, rpm |
| 0x40 | 4 B | ziarno nonce (jawne, **nie** ruszac przy odszyfrowywaniu) |
| 0x44 | f32 | paliwo, L |
| 0x48 | f32 | pojemnosc baku, L |
| 0x4C | f32 | predkosc, m/s (x 3.6 = km/h) |
| 0x54-0x5C | f32 x3 | cisnienie oleju, temp. wody, temp. oleju |
| 0x60-0x6C | f32 x4 | temperatura opon FL, FR, RL, RR, °C |
| 0x70 | i32 | numer pakietu (rosnacy; do odrzucania duplikatów) |
| 0x74 | i16 | biezace okrazenie |
| 0x76 | i16 | liczba okrazen (0 w time trial) |
| 0x78 | i32 | najlepsze okrazenie, ms (-1 = brak) |
| 0x7C | i32 | ostatnie okrazenie, ms (-1 = brak) |
| 0x80 | i32 | czas w grze (pora dnia), ms |
| 0x84 | i16 | pozycja w wyscigu |
| 0x86 | i16 | liczba aut |
| 0x88 | u16 x2 | progi swiatel zmiany biegów |
| 0x8E | u8 | flagi: bit 0 = na torze, bit 1 = pauza |
| 0x90 | u8 | bieg (dolny nibble: 0 = wsteczny, 15 = luz) / sugerowany bieg (górny nibble) |
| 0x91 | u8 | gaz 0-255 |
| 0x92 | u8 | hamulec 0-255 |
| 0xA4-0xB0 | f32 x4 | predkosc katowa kól, rad/s |
| 0xB4-0xC0 | f32 x4 | promien opony, m |
| 0xC4-0xD0 | f32 x4 | skok zawieszenia, m |
| 0xF4 | f32 | sprzeglo |
| 0x124 | i32 | ID auta |

Uwaga z implementacji: **0x70 to numer pakietu**, a nie czesc danych
okrazenia. Wczesniejsze opisy zbiorcze to mieszaly.

Predkosc w km/h = `0x4C * 3.6`. Gaz i hamulec dzielisz przez 2.55, zeby miec procenty.

### Czego GT7 nie daje

- **czasu biezacego okrazenia** — sa tylko czasy zamkniete (najlepszy, ostatni).
  Programy licza czas biezacy z wlasnego zegara albo z numeru próbki.
- **czasów sektorów** — do policzenia przez nas, z polozenia X/Z i linii
  sektorów (`telemetry/sectors.py`).
- **mieszanki i zuzycia opon** — jest temperatura, nie ma typu ani zuzycia.
- **temperatury hamulców**, cisnien opon, paliwa na okrazenie.
- **setupu auta** — w ogóle nie jest wysylany.
- Brak jakiegokolwiek pliku konfiguracyjnego; nie da sie wybrac, co wysylac.

### Dwie rzeczy, ktore wyszly przy implementacji

1. Konsola wysyla z **wlasnego portu 33739** na nasz **33740**. Dlatego nasz
   odbiornik nasluchuje na 33740, a heartbeat wysyla na 33739 konsoli — te dwa
   porty nie moga byc zamienione.
2. Ostatni bajt pakietu bywa `0x00`-`0x09` zamiast `0x80`. Poprawiamy wylacznie
   ten jeden, ostatni bajt (`fix_packet_end`). Zaden pole z tabeli powyzej nie
   lezy na koncu pakietu, wiec poprawka nie zmienia telemetrii.

Zrodla: [GT7 Datalogger — opis przechwytywania i odszyfrowania](https://docs.gt7-datalogger.com/internals/telemetry-capture),
[MacManley/gt7-udp (parser C++ z offsetami)](https://github.com/MacManley/gt7-udp),
[snipem/gt7dashboard](https://github.com/snipem/gt7dashboard),
[gt-telem (Python, PS4/PS5)](https://github.com/RaceCrewAI/gt-telem),
[TRACE — czyta strumien z PS4](https://github.com/ransh2014/gt7telemtrace),
[opis "co jest, a czego nie ma"](https://www.smoothoperator.tech/en/blog/gt7-telemetry).

---

## 3a. Co robi z tym zespol

- `telemetry/section_delta.py` liczy strate co 50 m wzgledem najlepszego
  okrazenia (po wyscigu, z pliku).
- `telemetry/live_delta.py` robi to samo na zywo, ze strumienia UDP.
- `telemetry/lap_filters.py` wycina ze statystyki okrazenia z zolta flaga,
  safety carem i korkiem.

## 4. Co z tego wynika dla szesciu rol

| Rola | F1 24 | ACC (PC) | GT7 (PS4) |
|---|---|---|---|
| Inzynier wyscigowy | pelne dane | czesciowe | prawie pelne (bez sektorów) |
| Analityk telemetrii | pelne dane | slabe (brak gazu/hamulca) | dobre (brak sektorów i mieszanek) |
| AI coach | pelne dane | slabe | dobre |
| AI pit team | pelne (paliwo, opony) | brak paliwa i opon | brak paliwa na okrazenie |
| Generator setupów | odczyt setupu + zachowanie auta | brak danych | tylko zachowanie auta |
| AI engineer (kod) | tak | tak | tak (trzeba dopisac adapter) |

Praktyczny wniosek: **F1 24 jest glówna gra do pracy zespolu**. GT7 jest drugi,
z ograniczeniem na sektory i opony. ACC na PS4 odpada — chyba ze kiedys
zagramy na PC.

## 5. Stan implementacji

Gotowe: adaptery F1 24, ACC (PC) i **GT7** (pakiet A i B, Salsa20, heartbeat),
wspolny model, zapis CSV/JSONL, liczenie sektorów z polozenia.

Nastepne kroki (dane):

1. GT7: linie sektorów dla twoich torów — z `--dump-positions`, patrz
   `docs/gt7.md` sekcja 7.
2. GT7: pakiet `C` (368 B) — typ nawierzchni per kolo i licznik czasu okrazenia.
   To jedyna droga, zeby miec czas biezacego okrazenia z gry, a nie z zegara PC.
3. F1 24: dodac Car Damage (10) dla stopnia zuzycia opon i Session History (11)
   dla historii okrazen.
4. ACC: wysylac `REQUEST_TRACK_DATA`, zeby znac nazwe toru od pierwszej sekundy.
