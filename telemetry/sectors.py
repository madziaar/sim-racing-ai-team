"""Linie sektorów i liczenie czasów sektorów.

GT7 nie wysyla czasów sektorów. F1 24 wysyla je w pakiecie, ale potrzebujemy
sposobu, ktory dziala w obu grach — dlatego liczymy sektory z polozenia auta.

Sa dwa rodzaje linii:

- `GateDistance`  — linia w metrach od startu okrazenia. Pasuje do F1 24, bo
  pakiet Session podaje `m_sector2LapDistanceStart` i `m_sector3LapDistanceStart`.
- `GateLine2D`    — odcinek w swiecie gry (X, Z). Pasuje do GT7, bo GT7 wysyla
  pozycje auta w metrach.

Trasy dopisuje sie do slownika `TRACKS` (albo tworzy przez
`layout_from_sector_starts`). Nowy tor = nowy wpis, bez zmian w kodzie.

Dokladnosc: czas przeciecia linii jest interpolowany miedzy dwiema próbkami,
wiec blad jest mniejszy niz jedna próbka (GT7: 60 Hz -> ok. 17 ms).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field


@dataclass(frozen=True)
class GateDistance:
    """Linia sektora w metrach od startu okrazenia."""

    sector: int
    distance_m: float


@dataclass(frozen=True)
class GateLine2D:
    """Linia sektora jako odcinek miedzy dwoma punktami (X, Z) w metrach."""

    sector: int
    ax: float
    az: float
    bx: float
    bz: float


@dataclass
class TrackLayout:
    """Uklad sektorów jednego toru."""

    name: str
    gates: tuple = ()
    lap_length_m: float | None = None
    mode: str = "distance"          # "distance" albo "line"
    notes: str = ""

    def __post_init__(self) -> None:
        gates = tuple(sorted(self.gates, key=lambda g: g.sector))
        self.gates = gates
        if self.mode not in ("distance", "line"):
            raise ValueError(f"nieznany tryb: {self.mode}")
        if gates and self.mode == "distance":
            for gate in gates:
                if not isinstance(gate, GateDistance):
                    raise TypeError("tryb distance wymaga GateDistance")
        if gates and self.mode == "line":
            for gate in gates:
                if not isinstance(gate, GateLine2D):
                    raise TypeError("tryb line wymaga GateLine2D")


@dataclass
class SectorEvent:
    """Zamkniecie sektora: sektor `sector` trwal `duration_ms`."""

    sector: int
    duration_ms: float
    lap_completed: bool
    time_ms: float


def layout_from_sector_starts(name: str, lap_length_m: float,
                              sector2_start_m: float,
                              sector3_start_m: float) -> TrackLayout:
    """Uklad toru z dystansów startu sektorów (tak podaje F1 24)."""
    return TrackLayout(
        name=name,
        mode="distance",
        lap_length_m=lap_length_m,
        gates=(
            GateDistance(1, 0.0),
            GateDistance(2, sector2_start_m),
            GateDistance(3, sector3_start_m),
        ),
    )


def circle_layout(name: str, radius_m: float, sector_angles_deg=(0.0, 120.0, 240.0)) -> TrackLayout:
    """Pomocniczy uklad na okregu — do testów i do sprawdzenia logiki.

    Linie sektorów sa POPRZECZNE do kierunku jazdy (wzdloz promienia).
    Linia styczna bylaby równolegla do ruchu auta i nigdy by sie nie przecila.
    """
    gates = []
    for sector, angle in zip((1, 2, 3), sector_angles_deg):
        rad = math.radians(angle)
        ux, uz = math.cos(rad), math.sin(rad)
        gates.append(GateLine2D(sector,
                                ux * radius_m * 0.5, uz * radius_m * 0.5,
                                ux * radius_m * 1.5, uz * radius_m * 1.5))
    return TrackLayout(name=name, mode="line", gates=tuple(gates),
                       lap_length_m=2 * math.pi * radius_m)


class SectorTracker:
    """Liczy czasy sektorów z kolejnych próbek polozenia auta.

    Uzycie:
        tracker = SectorTracker(layout)
        for sample in samples:
            events = tracker.update(t_ms, distance_m=..., x=..., z=...)
            # tracker.sector_times = {1: ms, 2: ms, 3: ms}
    """

    def __init__(self, layout: TrackLayout) -> None:
        self.layout = layout
        self.sector: int | None = None
        self.sector_times: dict[int, float] = {}
        self.lap = 0
        self.laps_completed = 0
        self._prev: tuple | None = None
        self._prev_t: float | None = None
        self._sector_start_t: float | None = None

    # --- API ---

    def update(self, t_ms: float, distance_m: float | None = None,
               x: float | None = None, z: float | None = None) -> list[SectorEvent]:
        if self.layout.mode == "distance":
            if distance_m is None:
                return []
            sample = (float(distance_m),)
        else:
            if x is None or z is None:
                return []
            sample = (float(x), float(z))

        if self._prev is None:
            self._prev = sample
            self._prev_t = t_ms
            self._sector_start_t = t_ms
            self.sector = self._initial_sector(sample)
            return []

        events = []
        for gate in self.layout.gates:
            t_cross = self._crossing_time(gate, sample, t_ms)
            if t_cross is None:
                continue
            event = self._enter(gate.sector, t_cross)
            if event is not None:
                events.append(event)

        self._prev = sample
        self._prev_t = t_ms
        return events

    def sector_time(self, sector: int) -> float | None:
        return self.sector_times.get(sector)

    # --- wewnetrzne ---

    def _initial_sector(self, sample: tuple) -> int:
        if self.layout.mode != "distance":
            return 1
        distance = sample[0]
        sector = 1
        for gate in self.layout.gates:
            if distance >= gate.distance_m:
                sector = gate.sector
        return sector

    def _enter(self, new_sector: int, t_cross: float) -> SectorEvent | None:
        event = None
        finished = self.sector
        lap_completed = new_sector == 1 and finished == 3
        if finished is not None and self._sector_start_t is not None:
            duration = t_cross - self._sector_start_t
            if duration > 0:
                self.sector_times[finished] = duration
                event = SectorEvent(sector=finished, duration_ms=duration,
                                    lap_completed=lap_completed, time_ms=t_cross)
                if lap_completed:
                    self.lap += 1
                    self.laps_completed += 1
        self.sector = new_sector
        self._sector_start_t = t_cross
        return event

    def _crossing_time(self, gate, sample: tuple, t_ms: float) -> float | None:
        if self.layout.mode == "distance":
            return self._cross_distance(gate, sample[0], t_ms)
        return self._cross_line(gate, sample, t_ms)

    def _cross_distance(self, gate: GateDistance, distance: float, t_ms: float) -> float | None:
        prev_d, = self._prev
        prev_t = self._prev_t
        if prev_t is None:
            return None

        if gate.distance_m == 0.0:
            # Powrót przez linie startu: dystans spada z konca okrazenia na poczatek.
            if self.layout.lap_length_m and prev_d > distance and prev_d > self.layout.lap_length_m / 2:
                span = (distance + self.layout.lap_length_m) - prev_d
                if span <= 0:
                    return None
                frac = (self.layout.lap_length_m - prev_d) / span
                return prev_t + frac * (t_ms - prev_t)
            return None

        if prev_d < gate.distance_m <= distance:
            span = distance - prev_d
            if span <= 0:
                return None
            frac = (gate.distance_m - prev_d) / span
            return prev_t + frac * (t_ms - prev_t)
        return None

    def _cross_line(self, gate: GateLine2D, sample: tuple, t_ms: float) -> float | None:
        px, pz = self._prev
        cx, cz = sample
        prev_t = self._prev_t
        if prev_t is None:
            return None
        frac = _segment_cross_fraction(px, pz, cx, cz,
                                       gate.ax, gate.az, gate.bx, gate.bz)
        if frac is None:
            return None
        return prev_t + frac * (t_ms - prev_t)


def _segment_cross_fraction(ax, az, bx, bz, cx, cz, dx, dz) -> float | None:
    """Ułamek drogi P0->P1, w ktorym przecina sie z odcinkiem C->D."""
    rx, rz = bx - ax, bz - az
    sx, sz = dx - cx, dz - cz
    denom = rx * sz - rz * sx
    if abs(denom) < 1e-9:
        return None
    t = ((cx - ax) * sz - (cz - az) * sx) / denom
    u = ((cx - ax) * rz - (cz - az) * rx) / denom
    if 0.0 <= t <= 1.0 and 0.0 <= u <= 1.0:
        return t
    return None


# --- rejestr torów ---
#
# Klucz = nazwa uzywana w `--track`. Tor dopisujesz jednym wpisem, bez zmian
# w kodzie. Dla F1 24 nie trzeba nic wpisywac: uklad powstaje z pakietu Session
# (`layout_from_sector_starts`). Dla GT7 trzeba podac linie w metrach swiata GT7
# — najlatwiej odczytac je z przejazdu (`--dump-positions`, patrz docs/gt7.md).

TRACKS: dict[str, TrackLayout] = {
    # Przyklad dzialajacego ukladu. To okrag testowy, nie prawdziwy tor.
    "test_circle": circle_layout("test_circle", radius_m=500.0),
}
