"""Analiza zakonczonego wyscigu z pliku CSV albo JSONL.

Wejscie: plik z `telemetry.model.Recorder` (albo CSV z tymi samymi kolumnami),
jedna linia na probke. Wyjscie: raport tekstowy i JSON.

Pojecia:

- okrazenie - grupa probek z tym samym `lap_number`; czas bierze sie z
  `last_lap_ms` nastepnego okrazenia (tak podaje F1 24), a gdy go nie ma -
  z najwiekszego `current_lap_ms` w grupie,
- okrazenie czyste - nie jest zjazdowe, wyjazdowe ani pierwsze w wyscigu,
- stint - okrazenia miedzy dwoma zjazdami do boxow,
- degradacja - nachylenie regresji liniowej czasu okrazenia do wieku opony
  (ms na okrazenie, tylko okrazenia czyste).

Uruchomienie:

    python -m telemetry.race_analysis data/f1_24_20261214.csv
    python -m telemetry.race_analysis data/f1_24_20261214.jsonl --json raport.json
"""

from __future__ import annotations

import argparse
import csv
import json
import statistics
import sys
from dataclasses import dataclass, field
from pathlib import Path

from . import lap_filters
from . import roles as team_roles
from . import section_delta
from .model import TelemetryFrame

# Kolumny liczbowe w CSV -> typ. Reszta kolumn jest tekstem albo jest pomijana.
_NUMBER_COLUMNS = {
    "received_at": float, "session_time": float,
    "speed_kmh": float, "throttle": float, "brake": float, "steer": float,
    "gear": int, "rpm": int, "position": int, "lap_number": int,
    "lap_distance_m": float, "track_position_pct": float,
    "pos_x": float, "pos_y": float, "pos_z": float,
    "current_lap_ms": int, "last_lap_ms": int, "best_lap_ms": int,
    "sector": int, "sector1_ms": int, "sector2_ms": int, "sector3_ms": int,
    "tyre_age_laps": int, "fuel_l": float, "fuel_laps": float,
    "ers_store_j": float, "ers_deployed_lap_j": float,
    "rain_intensity": float,
    "air_temp_c": float, "track_temp_c": float, "car_index": int,
}

# Roznica paliwa wieksza niz tyle litrow miedzy okrazeniami = tankowanie.
_REFUEL_L = 1.0


# --- czytanie pliku ---

def _number(value, cast):
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, (int, float)):
        return cast(value)
    text = str(value).strip()
    if not text:
        return None
    try:
        return cast(float(text))
    except ValueError:
        return None


def frame_from_row(row: dict) -> TelemetryFrame:
    """Jedna linia CSV albo jeden obiekt JSONL -> `TelemetryFrame`."""
    values = {}
    for name, cast in _NUMBER_COLUMNS.items():
        values[name] = _number(row.get(name), cast)

    temps = row.get("tyre_temp_c")
    if isinstance(temps, (list, tuple)):
        temps = tuple(float(t) for t in temps if t is not None)
    elif isinstance(temps, str) and temps.strip():
        temps = tuple(float(p) for p in temps.split(";") if p.strip())
    else:
        temps = None

    def text(name):
        value = row.get(name)
        return None if value in (None, "") else str(value)

    return TelemetryFrame(
        game=text("game") or "?",
        received_at=values["received_at"] or 0.0,
        source=text("source") or "",
        tyre_temp_c=temps or None,
        tyre_compound=text("tyre_compound"),
        flag=text("flag"),
        **{k: v for k, v in values.items() if k != "received_at"},
    )


def read_frames(path: str | Path) -> list[TelemetryFrame]:
    """Wczytaj ramki z CSV albo JSONL. Format rozpoznajemy po zawartosci."""
    path = Path(path)
    text = path.read_text(encoding="utf-8")
    frames = []
    stripped = text.lstrip()
    if path.suffix.lower() == ".jsonl" or stripped.startswith("{"):
        for line in text.splitlines():
            line = line.strip()
            if line:
                frames.append(frame_from_row(json.loads(line)))
    else:
        reader = csv.DictReader(text.splitlines())
        for row in reader:
            frames.append(frame_from_row(row))
    return frames


# --- model wyscigu ---

@dataclass
class Lap:
    number: int
    time_ms: int | None = None
    sector1_ms: int | None = None
    sector2_ms: int | None = None
    sector3_ms: int | None = None
    fuel_start_l: float | None = None
    fuel_end_l: float | None = None
    compound: str | None = None
    tyre_age: int | None = None
    vmax_kmh: float | None = None
    ers_kj: float | None = None
    rain: float | None = None
    flag: str | None = None       # yellow / sc / vsc (albo inna flaga z gry)
    traffic: bool = False         # korek: tempo spadlo, opona bez zmiany
    pit_in: bool = False     # po tym okrazeniu zjazd do boxow
    pit_out: bool = False    # to okrazenie jest wyjazdem z boxow

    @property
    def clean(self) -> bool:
        """Okrazenie do statystyki: bez zjazdu, bez flagi, bez korka."""
        if self.pit_in or self.pit_out or self.traffic:
            return False
        return self.flag not in lap_filters.EXCLUDING_FLAGS

    def as_dict(self) -> dict:
        return {
            "number": self.number,
            "time_ms": self.time_ms,
            "sector1_ms": self.sector1_ms,
            "sector2_ms": self.sector2_ms,
            "sector3_ms": self.sector3_ms,
            "compound": self.compound,
            "tyre_age": self.tyre_age,
            "fuel_start_l": self.fuel_start_l,
            "fuel_end_l": self.fuel_end_l,
            "rain": self.rain,
            "flag": self.flag,
            "traffic": self.traffic,
            "vmax_kmh": self.vmax_kmh,
            "ers_kj": self.ers_kj,
            "pit_in": self.pit_in,
            "pit_out": self.pit_out,
        }


@dataclass
class Stint:
    index: int
    laps: list[Lap]
    compound: str | None = None
    avg_ms: float | None = None
    best_ms: int | None = None
    best_lap: int | None = None
    degradation_ms_per_lap: float | None = None
    fuel_per_lap_l: float | None = None
    vmax_kmh: float | None = None
    segments: list[dict] = field(default_factory=list)   # odcinki po pogodzie

    @property
    def first_lap(self) -> int:
        return self.laps[0].number

    @property
    def last_lap(self) -> int:
        return self.laps[-1].number

    @property
    def clean_laps(self) -> list[Lap]:
        return [lap for lap in self.laps if lap.clean and lap.time_ms]


@dataclass
class RaceReport:
    game: str = "?"
    laps: list[Lap] = field(default_factory=list)
    stints: list[Stint] = field(default_factory=list)
    best_lap_ms: int | None = None
    best_lap_number: int | None = None
    avg_clean_ms: float | None = None
    median_clean_ms: float | None = None
    stdev_clean_ms: float | None = None
    worst_lap_ms: int | None = None
    worst_lap_number: int | None = None
    total_time_ms: int | None = None
    ideal_lap_ms: int | None = None
    vmax_kmh: float | None = None
    vmax_lap_number: int | None = None
    best_lap_vmax_kmh: float | None = None
    fuel_start_l: float | None = None
    fuel_end_l: float | None = None
    fuel_per_lap_l: float | None = None
    fuel_laps_left: float | None = None
    ers_total_kj: float | None = None
    ers_best_lap_kj: float | None = None
    conditions: dict = field(default_factory=dict)
    sections: dict = field(default_factory=dict)
    excluded: dict = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)

    # --- wyjscie ---

    def to_dict(self, include_roles: bool = True) -> dict:
        data = {
            "game": self.game,
            "lap_count": len(self.laps),
            "completed_laps": sum(1 for lap in self.laps if lap.time_ms),
            "clean_laps": sum(1 for lap in self.laps if lap.clean and lap.time_ms),
            "best_lap": {"number": self.best_lap_number, "time_ms": self.best_lap_ms},
            "avg_clean_ms": self.avg_clean_ms,
            "median_clean_ms": self.median_clean_ms,
            "stdev_clean_ms": self.stdev_clean_ms,
            "worst_lap": {"number": self.worst_lap_number, "time_ms": self.worst_lap_ms},
            "total_time_ms": self.total_time_ms,
            "ideal_lap_ms": self.ideal_lap_ms,
            "vmax_kmh": self.vmax_kmh,
            "vmax_lap_number": self.vmax_lap_number,
            "best_lap_vmax_kmh": self.best_lap_vmax_kmh,
            "fuel": {
                "start_l": self.fuel_start_l,
                "end_l": self.fuel_end_l,
                "per_lap_l": self.fuel_per_lap_l,
                "laps_left": self.fuel_laps_left,
            },
            "ers": {"total_kj": self.ers_total_kj,
                    "best_lap_kj": self.ers_best_lap_kj},
            "stints": [
                {
                    "index": stint.index,
                    "first_lap": stint.first_lap,
                    "last_lap": stint.last_lap,
                    "compound": stint.compound,
                    "laps": len(stint.laps),
                    "avg_ms": stint.avg_ms,
                    "best_ms": stint.best_ms,
                    "best_lap": stint.best_lap,
                    "degradation_ms_per_lap": stint.degradation_ms_per_lap,
                    "fuel_per_lap_l": stint.fuel_per_lap_l,
                    "vmax_kmh": stint.vmax_kmh,
                    "segments": stint.segments,
                }
                for stint in self.stints
            ],
            "conditions": self.conditions,
            "sections": self.sections,
            "excluded": self.excluded,
            "laps": [lap.as_dict() for lap in self.laps],
            "notes": self.notes,
        }
        if include_roles:
            data["roles"] = team_roles.collect(data)
        return data

    def _sections_text(self) -> list[str]:
        result = self.sections or {}
        lines = ["", "=== Odcinki ==="]
        if not result.get("available"):
            lines.append(f"  {result.get('note') or 'brak danych o dystansie'}")
            return lines
        lines.append(f"  Odniesienie: okrazenie #{result['reference_lap']}, "
                     f"krok {result['step_m']:.0f} m, porownano "
                     f"{result['laps_compared']} okrazen.")
        sections = result.get("sections") or []
        if sections:
            lines.append("  Najgorsze odcinki:")
            for item in sections:
                lines.append(f"    {item['start_m']:.0f}-{item['end_m']:.0f} m  "
                             f"okr. #{item['lap_number']}  "
                             f"+{item['loss_ms'] / 1000:.3f} s")
        else:
            lines.append("  Brak odcinkow ze strata.")
        if result.get("sector_loss_ms"):
            parts = "; ".join(f"{item['name']} {item['loss_ms'] / 1000:+.3f} s"
                              for item in result["sector_loss_ms"])
            lines.append(f"  Strata na sektor (srednia na okrazenie): {parts}")
        return lines

    def to_text(self, include_roles: bool = True) -> str:
        completed = sum(1 for lap in self.laps if lap.time_ms)
        lines = [f"=== Analiza wyscigu: {self.game}, {completed} okrazen ===",
                 ""]
        clean = sum(1 for lap in self.laps if lap.clean and lap.time_ms)
        reasons = []
        if self.excluded.get("flag"):
            reasons.append(f"{len(self.excluded['flag'])} flaga")
        if self.excluded.get("traffic"):
            reasons.append(f"{len(self.excluded['traffic'])} korek")
        if self.excluded.get("pit"):
            reasons.append(f"{len(self.excluded['pit'])} zjazd/wyjazd")
        suffix = (" (poza statystyka: " + ", ".join(reasons) + ")") if reasons else ""
        lines.append(f"Okrazenia:            {completed} z czasem, "
                     f"{clean} czystych, {len(self.stints)} stinty{suffix}")
        if self.best_lap_ms is not None:
            lines.append(f"Najlepsze okrazenie:  #{self.best_lap_number} "
                         f"{format_ms(self.best_lap_ms)}")
        if self.avg_clean_ms is not None:
            lines.append(f"Srednia (czyste):     {format_ms(self.avg_clean_ms)}")
        if self.median_clean_ms is not None:
            lines.append(f"Mediana:              {format_ms(self.median_clean_ms)}")
        if self.stdev_clean_ms is not None:
            lines.append(f"Odchylenie:           {self.stdev_clean_ms / 1000:.2f} s")
        if self.worst_lap_ms is not None:
            lines.append(f"Najgorsze:            #{self.worst_lap_number} "
                         f"{format_ms(self.worst_lap_ms)}")
        if self.total_time_ms is not None:
            lines.append(f"Czas przejazdu:       {format_ms(self.total_time_ms)} "
                         f"(suma okrazen)")
        if self.ideal_lap_ms is not None and self.best_lap_ms is not None:
            delta = self.ideal_lap_ms - self.best_lap_ms
            lines.append(f"Suma najlepszych sektorow: {format_ms(self.ideal_lap_ms)} "
                         f"({delta / 1000:+.3f} s do najlepszego okrazenia)")

        if self.vmax_kmh is not None:
            lines.append("")
            lines.append(f"V-max:                {self.vmax_kmh:.0f} km/h "
                         f"(okr. #{self.vmax_lap_number})")
        if self.best_lap_vmax_kmh is not None:
            lines.append(f"V-max na najlepszym:  {self.best_lap_vmax_kmh:.0f} km/h")
        if self.fuel_per_lap_l is not None:
            lines.append(f"Paliwo:               {fmt(self.fuel_start_l, 1)} L -> "
                         f"{fmt(self.fuel_end_l, 1)} L, "
                         f"{self.fuel_per_lap_l:.2f} L/okr.")
            if self.fuel_laps_left is not None:
                lines.append(f"Zapas na mecie:       {self.fuel_laps_left:.1f} okrazenia")
        if self.ers_total_kj is not None:
            lines.append(f"ERS:                  {self.ers_total_kj:.0f} kJ lacznie, "
                         f"najlepsze okrazenie "
                         f"{fmt(self.ers_best_lap_kj, 0)} kJ")

        if self.conditions:
            lines.append("")
            for key, label in CONDITIONS:
                stats = self.conditions.get(key)
                if not stats:
                    continue
                line = (f"Tempo ({label}, {stats['laps']} okr., sr. "
                        f"{format_ms(stats['avg_ms'])}): ")
                if stats.get("tyre_ms_per_lap") is not None:
                    line += (f"opona {stats['tyre_ms_per_lap']:+.0f} ms/okr., "
                             f"paliwo {stats['fuel_ms_per_l']:+.0f} ms/L.")
                else:
                    line += (f"degradacja opony "
                             f"{fmt(stats.get('degradation_ms_per_lap'), 0)} "
                             f"ms/okr. {stats.get('note') or ''}").rstrip()
                lines.append(line)

        lines.extend(self._sections_text())

        lines.append("")
        lines.append("Stinty:")
        for stint in self.stints:
            head = (f"  {stint.index}. okr. {stint.first_lap}-{stint.last_lap} "
                    f"({stint.compound or '?'}): {len(stint.laps)} okr.")
            detail = []
            if stint.avg_ms is not None:
                detail.append(f"srednia {format_ms(stint.avg_ms)}")
            if stint.best_ms is not None:
                detail.append(f"najlepsze {format_ms(stint.best_ms)} "
                              f"(#{stint.best_lap})")
            lines.append(head + (", " + ", ".join(detail) if detail else ""))
            extra = []
            if stint.degradation_ms_per_lap is not None:
                extra.append(f"degradacja {stint.degradation_ms_per_lap / 1000:+.3f} s/okr.")
            if stint.fuel_per_lap_l is not None:
                extra.append(f"paliwo {stint.fuel_per_lap_l:.2f} L/okr.")
            if stint.vmax_kmh is not None:
                extra.append(f"V-max {stint.vmax_kmh:.0f} km/h")
            if extra:
                lines.append("     " + ", ".join(extra))

        if include_roles:
            lines.extend(team_roles.team_text(self.to_dict(include_roles=False)))

        if self.notes:
            lines.append("")
            lines.append("Uwagi:")
            for note in self.notes:
                lines.append(f"  - {note}")
        return "\n".join(lines).rstrip() + "\n"


# --- budowa okrazen ---

def build_laps(frames: list[TelemetryFrame]) -> list[Lap]:
    """Pogrupuj ramki w okrazenia. Kolejnosc ramek = kolejnosc z pliku."""
    groups: list[list[TelemetryFrame]] = []
    numbers: list[int] = []
    for frame in frames:
        number = frame.lap_number
        if number is None:
            continue
        if numbers and numbers[-1] == number:
            groups[-1].append(frame)
        else:
            numbers.append(number)
            groups.append([frame])

    laps: list[Lap] = []
    for index, (number, group) in enumerate(zip(numbers, groups)):
        lap = Lap(number=number)

        currents = [f.current_lap_ms for f in group if f.current_lap_ms]
        next_last = None
        if index + 1 < len(groups):
            for frame in groups[index + 1]:
                if frame.last_lap_ms:
                    next_last = frame.last_lap_ms
                    break
        # Ostatnie okrazenie w pliku jest niezamkniete: nie ma nastepnego
        # okrazenia, wiec nie ma tez czasu. Nie podstawiamy current_lap_ms.
        if index + 1 < len(groups):
            lap.time_ms = next_last or (max(currents) if currents else None)
        elif next_last:
            lap.time_ms = next_last

        for attr in ("sector1_ms", "sector2_ms"):
            values = [getattr(f, attr) for f in group if getattr(f, attr)]
            setattr(lap, attr, max(values) if values else None)
        if lap.time_ms and lap.sector1_ms and lap.sector2_ms:
            if lap.time_ms > lap.sector1_ms + lap.sector2_ms:
                lap.sector3_ms = lap.time_ms - lap.sector1_ms - lap.sector2_ms

        fuels = [f.fuel_l for f in group if f.fuel_l is not None]
        if fuels:
            lap.fuel_start_l = fuels[0]
            lap.fuel_end_l = fuels[-1]

        compounds = [f.tyre_compound for f in group if f.tyre_compound]
        lap.compound = compounds[-1] if compounds else None
        ages = [f.tyre_age_laps for f in group if f.tyre_age_laps is not None]
        lap.tyre_age = ages[-1] if ages else None

        rains = [f.rain_intensity for f in group if f.rain_intensity is not None]
        lap.rain = rains[-1] if rains else None

        flags = [f.flag for f in group if f.flag]
        lap_filters.flag_lap(lap, flags)

        speeds = [f.speed_kmh for f in group if f.speed_kmh is not None]
        lap.vmax_kmh = max(speeds) if speeds else None

        ers = [f.ers_deployed_lap_j for f in group if f.ers_deployed_lap_j is not None]
        lap.ers_kj = max(ers) / 1000 if ers else None

        laps.append(lap)

    _mark_pit_stops(laps)
    return laps


def _mark_pit_stops(laps: list[Lap]) -> None:
    """Zjazd = nowy komplet opon, inna mieszanka albo tankowanie."""
    for previous, current in zip(laps, laps[1:]):
        pit = False
        if (previous.tyre_age is not None and current.tyre_age is not None
                and current.tyre_age < previous.tyre_age - 1):
            pit = True
        if (previous.compound and current.compound
                and previous.compound != current.compound):
            pit = True
        if (previous.fuel_end_l is not None and current.fuel_start_l is not None
                and current.fuel_start_l > previous.fuel_end_l + _REFUEL_L):
            pit = True
        if pit:
            previous.pit_in = True
            current.pit_out = True


# --- statystyka ---

def _regression_slope(points: list[tuple[float, float]]) -> float | None:
    """Nachylenie regresji liniowej y = a*x + b (metoda najmniejszych kwadratow)."""
    if len(points) < 3:
        return None
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    if len(set(xs)) < 2:
        return None
    mean_x = sum(xs) / len(xs)
    mean_y = sum(ys) / len(ys)
    sxx = sum((x - mean_x) ** 2 for x in xs)
    if abs(sxx) < 1e-12:
        return None
    sxy = sum((x - mean_x) * (y - mean_y) for x, y in points)
    return sxy / sxx


# Minimalna liczba czystych okrazen, zeby rozdzielic opone i paliwo.
MIN_FIT_LAPS = 10

CONDITIONS = (("dry", "sucho"), ("wet", "deszcz"))


def condition_of(lap: Lap) -> str | None:
    """Warunek okrazenia z `rain_intensity`. None = gra nie podala pogody."""
    if lap.rain is None:
        return None
    return "sucho" if lap.rain <= 0.0 else "deszcz"


def _segments(laps: list[Lap]) -> list[dict]:
    """Podziel okrazenia stintu na odcinki o tej samej pogodzie."""
    groups: list[dict] = []
    for lap in laps:
        condition = condition_of(lap)
        if condition is None or not lap.time_ms:
            continue
        if groups and groups[-1]["condition"] == condition:
            groups[-1]["laps"].append(lap)
        else:
            groups.append({"condition": condition, "laps": [lap]})

    out = []
    for group in groups:
        items = group["laps"]
        # Tempo i degradacja z okrazen czystych: in-lap i out-lap to inna jazda.
        clean = [lap for lap in items if lap.clean] or items
        times = [lap.time_ms for lap in clean]
        points = [(lap.tyre_age, lap.time_ms) for lap in clean
                  if lap.tyre_age is not None and lap.time_ms]
        out.append({
            "condition": group["condition"],
            "first_lap": items[0].number,
            "last_lap": items[-1].number,
            "laps": len(items),
            "clean_laps": len(clean),
            "avg_ms": sum(times) / len(times),
            "best_ms": min(times),
            "degradation_ms_per_lap": _regression_slope(points),
        })
    return out


def fit_pace(laps: list[Lap]) -> dict:
    """Regresja wieloraka: czas = a * wiek_opony + b * paliwo + c.

    Zwraca a w ms na okrazenie i b w ms na litr. Wiek opony i paliwo rosna
    i spadaja razem w jednym stincie, dlatego przy malo zmiennosci wspolczynniki
    sa niestabilne - wtedy mowimy o tym wprost.
    """
    points = [(lap.tyre_age, lap.fuel_start_l, lap.time_ms) for lap in laps
              if lap.tyre_age is not None and lap.fuel_start_l is not None
              and lap.time_ms]
    result = {
        "laps": len(points),
        "tyre_ms_per_lap": None,
        "fuel_ms_per_l": None,
        "tyre_only_ms_per_lap": _regression_slope(
            [(age, time) for age, _fuel, time in points]),
        "note": None,
    }
    if len(points) < MIN_FIT_LAPS:
        result["note"] = (f"Za malo danych: {len(points)} czystych okrazen "
                          f"(potrzeba {MIN_FIT_LAPS}). Podaje tylko "
                          f"degradacje opony.")
        return result

    count = len(points)
    mean_age = sum(p[0] for p in points) / count
    mean_fuel = sum(p[1] for p in points) / count
    mean_time = sum(p[2] for p in points) / count

    s11 = sum((p[0] - mean_age) ** 2 for p in points)
    s22 = sum((p[1] - mean_fuel) ** 2 for p in points)
    s12 = sum((p[0] - mean_age) * (p[1] - mean_fuel) for p in points)
    b1 = sum((p[0] - mean_age) * (p[2] - mean_time) for p in points)
    b2 = sum((p[1] - mean_fuel) * (p[2] - mean_time) for p in points)

    det = s11 * s22 - s12 * s12
    if s11 <= 0 or s22 <= 0 or abs(det) < 1e-9 * max(1.0, s11 * s22):
        result["note"] = (f"Wiek opony i paliwo sa wspolliniowe: nie da sie "
                          f"rozdzielic na {count} okrazeniach. Podaje tylko "
                          f"degradacje opony.")
        return result

    correlation = s12 / (s11 * s22) ** 0.5
    if abs(correlation) > 0.98:
        result["note"] = (f"Wiek opony i paliwo sa prawie wspolliniowe "
                          f"(r={correlation:+.2f}) na {count} okrazeniach: "
                          f"wynik jest niestabilny, podaje degradacje opony.")
        return result

    result["tyre_ms_per_lap"] = (b1 * s22 - b2 * s12) / det
    result["fuel_ms_per_l"] = (b2 * s11 - b1 * s12) / det
    if abs(correlation) > 0.90:
        result["note"] = (f"Uwaga: wiek opony i paliwo sa skorelowane "
                          f"(r={correlation:+.2f}); wspolczynniki sa przyblizone.")
    return result


def condition_stats(laps: list[Lap], stints: list[Stint]) -> dict:
    """Tempo i degradacja osobno dla sucha i deszczu.

    Degradacji nie liczymy z calego warunku naraz: w jednym warunku moga byc
    dwie rozne mieszanki (np. Inter na poczatku, C3 po zmianie). Dlatego
    bierzemy wspolczynnik opony z regresji dwuczynnikowej, a gdy jej nie ma -
    srednia wazona degradacji odcinkow stintow.
    """
    out = {}
    for key, label in CONDITIONS:
        subset = [lap for lap in laps if condition_of(lap) == label
                  and lap.clean and lap.time_ms]
        if not subset:
            continue
        times = [lap.time_ms for lap in subset]
        stats = fit_pace(subset)

        weighted = []
        for stint in stints:
            for segment in stint.segments:
                slope = segment.get("degradation_ms_per_lap")
                if segment.get("condition") == label and slope is not None:
                    weight = segment.get("clean_laps") or segment.get("laps") or 1
                    weighted.append((weight, slope))
        segment_slope = (sum(w * v for w, v in weighted) / sum(w for w, _ in weighted)
                         if weighted else None)

        stats.update({
            "avg_ms": sum(times) / len(times),
            "best_ms": min(times),
            "segment_degradation_ms_per_lap": segment_slope,
            "degradation_ms_per_lap": (stats["tyre_ms_per_lap"]
                                       if stats["tyre_ms_per_lap"] is not None
                                       else segment_slope),
        })
        out[key] = stats
    return out


def split_stints(laps: list[Lap]) -> list[Stint]:
    """Podziel okrazenia na stinty w miejscu zjazdu do boxow."""
    if not laps:
        return []
    stints: list[Stint] = []
    current: list[Lap] = []
    for lap in laps:
        if not lap.time_ms:
            continue    # okrazenie bez czasu (ogon pliku) nie nalezy do stintu
        current.append(lap)
        if lap.pit_in:
            stints.append(Stint(index=len(stints) + 1, laps=current))
            current = []
    if current:
        stints.append(Stint(index=len(stints) + 1, laps=current))

    for stint in stints:
        clean = stint.clean_laps
        compounds = [lap.compound for lap in stint.laps if lap.compound]
        stint.compound = statistics.mode(compounds) if compounds else None
        times = [lap.time_ms for lap in clean]
        if times:
            stint.avg_ms = sum(times) / len(times)
            stint.best_ms = min(times)
            stint.best_lap = next(lap.number for lap in clean
                                  if lap.time_ms == stint.best_ms)
        points = [(lap.tyre_age, lap.time_ms) for lap in clean
                  if lap.tyre_age is not None and lap.time_ms]
        stint.degradation_ms_per_lap = _regression_slope(points)
        first, last = stint.laps[0], stint.laps[-1]
        if (first.fuel_start_l is not None and last.fuel_end_l is not None
                and len(stint.laps) > 0):
            used = first.fuel_start_l - last.fuel_end_l
            if used > 0:
                stint.fuel_per_lap_l = used / len(stint.laps)
        speeds = [lap.vmax_kmh for lap in stint.laps if lap.vmax_kmh is not None]
        stint.vmax_kmh = max(speeds) if speeds else None
        stint.segments = _segments(stint.laps)
    return stints


def analyse(frames: list[TelemetryFrame], game: str | None = None,
            keep_traffic: bool = False) -> RaceReport:
    """Zbuduj raport z listy ramek.

    `keep_traffic=True` (flaga `--keep-traffic`) zostawia okrazenia w korku
    w statystyce.
    """
    report = RaceReport()
    if frames:
        report.game = game or frames[0].game or "?"
    report.laps = build_laps(frames)
    report.stints = split_stints(report.laps)
    marked = lap_filters.mark_traffic(report.laps, report.stints,
                                      keep=keep_traffic)
    if marked:
        # korek zmienia sklad stintu w statystyce, wiec liczymy stinty jeszcze raz
        report.stints = split_stints(report.laps)
    report.conditions = condition_stats(report.laps, report.stints)
    # Delta odcinkow porownuje tylko okrazenia czyste: bez zjazdow, flag i korka.
    excluded_laps = {lap.number for lap in report.laps if not lap.clean}
    report.sections = section_delta.analyse(frames, exclude=excluded_laps)

    timed = [lap for lap in report.laps if lap.time_ms]
    clean = [lap for lap in report.laps if lap.clean and lap.time_ms]
    if not timed:
        report.notes.append("Brak zamknietych okrazen w pliku.")
        return report

    best = min(timed, key=lambda lap: lap.time_ms)
    report.best_lap_ms = best.time_ms
    report.best_lap_number = best.number
    report.best_lap_vmax_kmh = best.vmax_kmh

    if clean:
        times = [lap.time_ms for lap in clean]
        report.avg_clean_ms = sum(times) / len(times)
        report.median_clean_ms = statistics.median(times)
        if len(times) > 1:
            report.stdev_clean_ms = statistics.pstdev(times)
        worst = max(timed, key=lambda lap: lap.time_ms)
        report.worst_lap_ms = worst.time_ms
        report.worst_lap_number = worst.number
    else:
        # Same zjazdy i wyjazdy (np. plik z jednym okrazeniem) - licz ze wszystkich.
        times = [lap.time_ms for lap in timed]
        report.avg_clean_ms = sum(times) / len(times)
        report.median_clean_ms = statistics.median(times)
        report.worst_lap_ms = max(times)
        report.worst_lap_number = next(lap.number for lap in timed
                                       if lap.time_ms == report.worst_lap_ms)

    report.total_time_ms = sum(lap.time_ms for lap in timed)

    sector_best = []
    for attr in ("sector1_ms", "sector2_ms", "sector3_ms"):
        values = [getattr(lap, attr) for lap in (clean or timed)
                  if getattr(lap, attr)]
        sector_best.append(min(values) if values else None)
    if all(sector_best):
        report.ideal_lap_ms = sum(sector_best)

    speeds = [(lap.vmax_kmh, lap.number) for lap in report.laps
              if lap.vmax_kmh is not None]
    if speeds:
        report.vmax_kmh, report.vmax_lap_number = max(speeds)

    fuels = [(lap.fuel_start_l, lap.fuel_end_l) for lap in report.laps
             if lap.fuel_start_l is not None and lap.fuel_end_l is not None]
    if fuels:
        report.fuel_start_l = fuels[0][0]
        report.fuel_end_l = fuels[-1][1]
        used = report.fuel_start_l - report.fuel_end_l
        if used > 0 and len(timed) >= 2:
            # Paliwo start = poczatek okrazenia 1, paliwo koniec = koniec ostatniego.
            report.fuel_per_lap_l = used / len(timed)
            if report.fuel_per_lap_l > 0:
                report.fuel_laps_left = report.fuel_end_l / report.fuel_per_lap_l
    else:
        report.notes.append("Brak paliwa w danych (gra nie wysyla albo pole puste).")

    ers = [lap.ers_kj for lap in report.laps if lap.ers_kj is not None]
    if ers:
        report.ers_total_kj = sum(ers)
        report.ers_best_lap_kj = best.ers_kj
    else:
        report.notes.append("Brak ERS w danych: to pole ma tylko F1 24 "
                            "(Car Status), GT7 i ACC go nie wysylaja.")

    flag_laps = [lap for lap in report.laps
                 if lap.flag in lap_filters.EXCLUDING_FLAGS]
    traffic_laps = [lap for lap in report.laps if lap.traffic]
    report.excluded = {
        "flag": [lap.number for lap in flag_laps],
        "traffic": [lap.number for lap in traffic_laps],
        "pit": [lap.number for lap in report.laps
                if lap.pit_in or lap.pit_out],
    }
    if not any(lap.flag for lap in report.laps):
        report.notes.append("Brak danych o flagach: w pliku nie ma kolumny flag "
                            "(starsze nagrania).")
    if flag_laps:
        report.notes.append(
            f"Z analizy wypadlo {len(flag_laps)} okrazen z flaga: "
            f"{', '.join('#' + str(lap.number) for lap in flag_laps[:6])}.")
    if traffic_laps:
        report.notes.append(
            f"Z analizy wypadlo {len(traffic_laps)} okrazen w korku: "
            f"{', '.join('#' + str(lap.number) for lap in traffic_laps[:6])} "
            f"(prog {lap_filters.TRAFFIC_SIGMA:.0f} odchylenia od mediany stintu, "
            f"bez zmiany opony).")

    if clean and clean[0].number == report.laps[0].number:
        report.notes.append("Okrazenie 1 (start stojacy) liczy sie jako czyste.")

    missing = [lap.number for lap in report.laps if not lap.time_ms]
    if missing:
        report.notes.append(f"Okrazenia bez czasu (ostatnie w pliku): {missing}.")
    return report


# --- formatowanie ---

def format_ms(ms: float | None) -> str:
    if ms is None:
        return "-"
    total = int(round(ms))
    minutes, rest = divmod(total, 60000)
    seconds, milli = divmod(rest, 1000)
    if minutes:
        return f"{minutes}:{seconds:02d}.{milli:03d}"
    return f"{seconds}.{milli:03d} s"


def fmt(value: float | None, digits: int = 1) -> str:
    return "-" if value is None else f"{value:.{digits}f}"


# --- CLI ---

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Analiza zakonczonego wyscigu z pliku CSV albo JSONL")
    parser.add_argument("file", help="plik CSV albo JSONL z telemetry/model.py")
    parser.add_argument("--json", default=None,
                        help="zapisz raport JSON do tego pliku")
    parser.add_argument("--format", choices=("text", "json"), default="text",
                        help="co wypisac na ekran (domyslnie text)")
    parser.add_argument("--roles", action=argparse.BooleanOptionalAction,
                        default=True,
                        help="sekcja Zespol w raporcie (--no-roles wylacza)")
    parser.add_argument("--keep-traffic", action="store_true",
                        help="zostaw okrazenia w korku w statystyce")
    return parser


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    path = Path(args.file)
    if not path.exists():
        print(f"nie ma pliku {path}", file=sys.stderr)
        return 2
    frames = read_frames(path)
    report = analyse(frames, keep_traffic=args.keep_traffic)
    payload = json.dumps(report.to_dict(include_roles=args.roles), indent=2,
                         ensure_ascii=False)

    if args.json:
        Path(args.json).write_text(payload + "\n", encoding="utf-8")
    if args.format == "json":
        print(payload)
    else:
        print(report.to_text(include_roles=args.roles), end="")
        if args.json:
            print(f"\nJSON: {args.json}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
