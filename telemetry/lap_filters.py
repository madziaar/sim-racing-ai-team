"""Filtry okrazen: flagi i korek.

Dwa powody, zeby okrazenie wypadlo ze statystyki:

- flaga (zolta, safety car, virtual safety car) - tempo nie jest tempem jazdy,
- korek - tempo spadlo wyraznie, ale opona jest ta sama (auto stoi za kim
  albo jedzie w brudnym powietrzu).

Funkcje dzialaja na obiektach z `race_analysis.Lap` (atrybuty `flag`,
`traffic`, `time_ms`, `compound`, `tyre_age`). Nie importuja tego modulu,
zeby nie robic cyklu.
"""

from __future__ import annotations

import statistics

# Flagi, ktore wycinaja okrazenie ze statystyki (kolejnosc = waznosc).
EXCLUDING_FLAGS = ("yellow", "sc", "vsc")
FLAG_PRIORITY = ("sc", "vsc", "yellow")

# Prog korka: tyle odchylen od mediany stintu.
TRAFFIC_SIGMA = 3.0


def flag_lap(lap, flags) -> str | None:
    """Ustaw `lap.flag` na najwazniejsza flage z listy (`yellow`, `sc`, `vsc`).

    Kolejnosc waznosci: sc, vsc, yellow. Zwraca ustawiona flage albo None.
    """
    present = {str(name).lower() for name in (flags or []) if name}
    for name in FLAG_PRIORITY:
        if name in present:
            lap.flag = name
            return name
    return None


def is_excluded_flag(lap) -> bool:
    return bool(lap.flag) and lap.flag in EXCLUDING_FLAGS


def is_clean_dict(lap: dict) -> bool:
    """To samo dla dict z JSON-a (rola czyta dict, nie obiekt Lap)."""
    if lap.get("pit_in") or lap.get("pit_out") or lap.get("traffic"):
        return False
    return lap.get("flag") not in EXCLUDING_FLAGS


def _limit_without(base: list, candidate) -> float | None:
    """Mediana + 3 odchylenia z pozostalych okrazen stintu.

    Liczymy bez kandydata, bo jeden wolny okrazenie psuje odchylenie i sam
    siebie usprawiedliwia (przy 7 okrazeniach jedno odchylenie to zawsze
    mniej niz 3 sigma).
    """
    others = [lap.time_ms for lap in base if lap is not candidate]
    if len(others) < 4:
        return None
    deviation = statistics.pstdev(others)
    if deviation <= 0:
        return None
    return statistics.median(others) + TRAFFIC_SIGMA * deviation


def _trend_limit(base: list, candidate) -> float | None:
    """Prog z linii degradacji stintu: trend + 3 odchylenia reszt.

    Bez tego zwykle zuzycie opony (koniec stintu) wyglada jak korek, bo jest
    daleko od mediany. Wzgorze trendu to normalne starzenie sie opony.
    """
    points = [(lap.tyre_age, lap.time_ms) for lap in base
              if lap is not candidate and lap.tyre_age is not None and lap.time_ms]
    if len(points) < 4 or candidate.tyre_age is None:
        return None
    count = len(points)
    mean_x = sum(x for x, _y in points) / count
    mean_y = sum(y for _x, y in points) / count
    sxx = sum((x - mean_x) ** 2 for x, _y in points)
    if sxx <= 0:
        return None
    sxy = sum((x - mean_x) * (y - mean_y) for x, y in points)
    slope = sxy / sxx
    intercept = mean_y - slope * mean_x
    residuals = [y - (slope * x + intercept) for x, y in points]
    deviation = statistics.pstdev(residuals)
    expected = slope * candidate.tyre_age + intercept
    return expected + TRAFFIC_SIGMA * deviation


def mark_traffic(laps: list, stints: list, keep: bool = False) -> int:
    """Oznacz okrazenia w korku jako `traffic`. Zwraca liczbe oznaczonych.

    Warunki naraz:

    - czas gorszy niz mediana pozostalych okrazen stintu + 3 odchylenia
      (i niz linia degradacji stintu + 3 odchylenia reszt),
    - opona bez zmiany: ta sama mieszanka i wiek wiekszy dokladnie o 1,
    - to nie jest in-lap ani out-lap.

    `keep=True` (flaga `--keep-traffic`) nie oznacza nic.
    """
    if keep:
        return 0

    marked = 0
    for stint in stints:
        base = [lap for lap in stint.laps
                if lap.time_ms and not lap.pit_in and not lap.pit_out
                and not is_excluded_flag(lap)]
        previous = None
        for lap in stint.laps:
            if lap.time_ms and lap in base:
                median_limit = _limit_without(base, lap)
                trend_limit = _trend_limit(base, lap)
                limit = (max(median_limit, trend_limit)
                         if trend_limit is not None else median_limit)
                if limit is not None and lap.time_ms > limit \
                        and _tyre_unchanged(previous, lap):
                    lap.traffic = True
                    marked += 1
            previous = lap
    return marked


def _tyre_unchanged(previous, lap) -> bool:
    """Opona bez zmiany i bez zjazdu: ta sama mieszanka, wiek +1."""
    if lap.pit_in or lap.pit_out:
        return False
    if previous is None:
        return False
    if not previous.compound or not lap.compound:
        return False
    if previous.compound != lap.compound:
        return False
    if previous.tyre_age is None or lap.tyre_age is None:
        return False
    return lap.tyre_age == previous.tyre_age + 1
