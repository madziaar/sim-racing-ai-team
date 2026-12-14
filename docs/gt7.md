# GT7 — jak zlapac pierwsze prawdziwe dane

GT7 wysyla telemetrie po sieci lokalnej, na PS4 i PS5. W grze **nie ma
zadnego przelacznika** — strumien rusza, gdy program na komputerze o niego
poprosi. Ten poradnik prowadzi krok po kroku od zera do pliku CSV.

## 1. Znajdz IP konsoli

**PS4:** Ustawienia → Sieć → Status połączenia → *Adres IPv4* (np. `192.168.1.30`).
**PS5:** Ustawienia → Sieć → Status połączenia → *Adres IPv4*.

Zapisz ten adres. Przyda sie tez w routerze, zeby konsola zawsze dostawala
ten sam adres (DHCP reservation) — inaczej po restarcie routera IP moze sie
zmienic i odbiornik bedzie czekal na zly adres.

## 2. Sprawdz siec

- Komputer i konsola musza byc w **tej samej sieci** (ten sam router).
- Kabel albo Wi-Fi — oba dzialaja. Kabel jest lepszy: 60 pakietów na sekunde
  po slabym Wi-Fi przychodzi z opóznieniem.
- Jesli router ma wlaczone "AP isolation" / "client isolation", urzadzenia
  nie widza sie nawzajem. Wylacz to albo uzyj kabla.
- Zapora Windows: przy pierwszym uruchomieniu zezwól Pythonowi na
  **UDP port 33740**. Bez tego pakiety dochodza do komputera i sa odrzucane.

## 3. Ustawienia w grze

Nie ma czego wlaczac. Wazne jest tylko to, zeby **jechac na torze**:

- menu, garaz, ekran ladowania: brak danych,
- powtórka: brak danych,
- Sport Mode: pakiet B moze byc niedostepny — wtedy uzyj pakietu A,
- tryb Time Trial: liczba okrazen moze byc zerowa, czasy okrazen sa.

## 4. Uruchom odbiornik

```bash
python -m telemetry.receiver --game gt7 --ps4-ip 192.168.1.30
```

Co robi program:

1. otwiera UDP port **33740** i nasluchuje,
2. co **1 s** wysyla jeden bajt `A` na **IP konsoli : 33739** (heartbeat),
3. konsola odpowiada na port 33740, ok. **60 razy na sekunde**,
4. kazdy pakiet jest odszyfrowywany Salsa20, sprawdzany (magic `G7S0`),
   zamieniany na wspolna ramke i zapisywany do `data/gt7_*.csv` oraz `.jsonl`.

Bez heartbeatu gra przestaje wysylac po ok. 1.6 s. Dlatego domyslnie wysylamy
go co 1000 ms. Mozesz zwiekszyc czestosc:

```bash
python -m telemetry.receiver --game gt7 --ps4-ip 192.168.1.30 --heartbeat-ms 500
```

## 5. Jak sprawdzic, ze dane leca

Program raz na sekunde wypisuje linie:

```
[gt7]  59.8 pkt/s |  59.8 ramek/s | 248.6 km/h | bieg 4 | okr. 3 | sektor 2 | czas None opony 86/87/88/89C
```

Co czytac:

| Objaw | Znaczenie |
|---|---|
| `59.8 pkt/s`, rosnie `ramek/s` | wszystko dziala |
| `0.0 pkt/s` i `czekam na dane...` | konsola nic nie wysyla |
| pakiety sa, ale `bledy odszyfrowania` rosnie | zly klucz/nonce — zglos blad, nie kombinuj |
| `poprawiony koniec pakietu` > 0 | normalne: gra czasem konczy pakiet bajtem 0x0X, poprawiamy na 0x80 |
| `odrzuconych` rosnie | duplikaty pakietów (norma przy Wi-Fi) albo pakiety z innej sesji |

Jesli po 5 sekundach nie ma nic, program sam wypisze liste rzeczy do sprawdzenia.
Najczestsze przyczyny, w kolejnosci prawdopodobienstwa:

1. zle IP konsoli (sprawdz w Ustawieniach sieci),
2. gra jest w menu, nie na torze,
3. zapora Windows blokuje UDP 33740,
4. konsola i PC sa w innych podsieciach (np. jedno na 2.4 GHz "guest", drugie na 5 GHz),
5. inny program zajmuje port 33740 (tylko jeden moze nasluchiwac).

## 6. Co dostajesz, a czego nie ma

Jest: predkosc, obroty, bieg, gaz, hamulec, pozycja X/Y/Z, paliwo, czas
ostatniego i najlepszego okrazenia, numer okrazenia, pozycja w wyscigu,
temperatura 4 opon, predkosc katowa kól, skok zawieszenia, sprzeglo.

**Nie ma** (nie wypelniamy zerami):

- czasu biezacego okrazenia — gra go nie wysyla; sa tylko czasy zamkniete,
- czasów sektorów — liczymy je sami (patrz nizej),
- mieszanki i zuzycia opon,
- temperatury hamulców, cisnien opon,
- paliwa na okrazenie,
- setupu auta,
- temperatury powietrza i toru.

## 7. Sektory: dodaj swoj tor

GT7 nie wysyla sektorów, wiec liczymy je z polozenia auta (X, Z w metrach
swiata gry). Trzeba podac trzy linie: start/meta, start sektora 2, start
sektora 3. Linia to odcinek poprzeczny do toru — dwa punkty.

**Krok 1 — nagraj polozenia** z jednego okrazenia:

```bash
python -m telemetry.receiver --game gt7 --ps4-ip 192.168.1.30 --dump-positions
```

W katalogu `data/` powstanie `gt7_positions_*.csv` z kolumnami
`t_ms,x,z,speed_kmh`.

**Krok 2 — wybierz punkty** w miejscach, gdzie chcesz miec granice sektorów.
Wazne: linia musi przecinac tor pod katem, nie isc wzdluz toru.

**Krok 3 — dopisz tor** w `telemetry/sectors.py`:

```python
TRACKS["monza"] = TrackLayout(
    name="monza",
    mode="line",
    lap_length_m=5793.0,
    gates=(
        GateLine2D(1, 120.0, -35.0, 148.0, -22.0),   # start/meta
        GateLine2D(2, -210.0, 480.0, -190.0, 512.0), # start sektora 2
        GateLine2D(3, 610.0, 905.0, 640.0, 880.0),   # start sektora 3
    ),
)
```

**Krok 4 — uruchom z torem:**

```bash
python -m telemetry.receiver --game gt7 --ps4-ip 192.168.1.30 --track monza
```

Czas przeciecia linii jest liczony z interpolacja miedzy dwiema próbkami, wiec
blad jest mniejszy niz jedna próbka (60 Hz → ok. 17 ms). Sektory pojawia sie
w kolumnach `sector1_ms`, `sector2_ms`, `sector3_ms` po pierwszym okrazeniu.

Uwaga: wspólrzedne powyzej to **przyklad formatu**, nie prawdziwe punkty Monzy.
Prawdziwe bierzesz z `--dump-positions` na swojej konsoli.

Dla F1 24 nie trzeba nic dopisywac: pakiet Session podaje dlugosc toru i dystans
startu sektora 2 i 3, a `F1UdpAdapter.layout()` buduje z tego uklad automatycznie
(`layout_from_sector_starts`).

## 8. Pakiet A czy B?

| Heartbeat | Rozmiar | Co daje |
|---|---|---|
| `A` (domyslnie) | 296 B | wszystko z sekcji 6 |
| `B` | 316 B | to samo + obrót kierownicy i przyspieszenia |

```bash
python -m telemetry.receiver --game gt7 --ps4-ip 192.168.1.30 --packet b
```

Adapter czyta oba. Nieznany rozmiar pakietu jest odrzucany i liczony w
`bledy odszyfrowania`.

## 9. Diagnostyka jednym zdaniem

- **`0 pkt/s`** — konsola nie dostaje heartbeatu albo nie jest na torze.
- **`zakres 59-60 pkt/s`, `ramek/s` mniejsze** — odrzucamy duplikaty i pakiety
  poza kolejnoscia. To normalne, dane i tak sa kompletne.
- **`bledy odszyfrowania` > 0 przy dzialajacym strumieniu** — przyszly pakiety
  innego formatu (np. `C` z nowszej wersji gry). Zaktualizuj `PACKET_TYPES`.
