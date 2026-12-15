"""Delta na zywo: ile tracisz albo zyskujesz wzgledem najlepszego okrazenia.

Wzorzec to mapa dystans -> czas najlepszego okrazenia. Ze strumienia probek
(dystans i czas biezacego okrazenia) liczymy co 50 m roznice:

    delta = czas wzorca w tym miejscu - twoj czas w tym miejscu

Ujemna delta = strata, dodatnia = zysk. Na koniec okrazenia dochodzi
podsumowanie po sektorach. Okrazenie szybsze od wzorca samo zostaje wzorcem.

Uzycie w kodzie:

    live = LiveDelta()
    for frame in frames:                 # 20 Hz ze strumienia UDP
        for message in live.feed(frame):
            print(message)

Uzycie w odbiorniku: `python -m telemetry.receiver --game f1 --live-delta`.
"""

from __future__ import annotations

from dataclasses import dataclass

from .section_delta import _time_at

STEP_M = 50.0


def format_ms(ms: float | None) -> str:
    if ms is None:
        return "-"
    total = int(round(ms))
    minutes, rest = divmod(total, 60000)
    seconds, milli = divmod(rest, 1000)
    if minutes:
        return f"{minutes}:{seconds:02d}.{milli:03d}"
    return f"{seconds}.{milli:03d} s"


@dataclass
class DeltaMessage:
    """Komunikat na zywo. `text` jest gotowy do wypisania."""

    kind: str                    # "section" | "sector" | "reference" | "info"
    text: str
    delta_ms: float | None = None
    distance_m: float | None = None
    sector: int | None = None

    def __str__(self) -> str:
        return self.text


class LiveDelta:
    """Liczy delte na zywo wzgledem zapisanego wzorca."""

    def __init__(self, step_m: float = STEP_M) -> None:
        self.step_m = float(step_m)
        self.reference: list[tuple[float, float, int | None]] | None = None
        self.reference_lap_ms: float | None = None
        self.reference_lap_number: int | None = None
        self._samples: list[tuple[float, float, int | None]] = []
        self._last_distance: float | None = None
        self._last_time: float | None = None
        self._last_section: int | None = None
        self._lap_number: int | None = None
        self._sector_delta: dict[int, float] = {}
        self._sector_entry: dict[int, float] = {}
        self._last_sector: int | None = None
        self._pending_reference = False

    # --- API ---

    def set_reference(self, samples, lap_ms: float | None = None,
                      lap_number: int | None = None) -> None:
        """Ustaw wzorzec z listy (dystans, czas) albo (dystans, czas, sektor)."""
        prepared = []
        for item in samples:
            distance, time_ms = item[0], item[1]
            sector = item[2] if len(item) > 2 else None
            prepared.append((float(distance), float(time_ms), sector))
        prepared.sort(key=lambda row: row[0])
        self.reference = prepared or None
        self.reference_lap_ms = lap_ms
        self.reference_lap_number = lap_number

    def set_reference_from_frames(self, frames, lap_number: int | None = None,
                                  lap_ms: float | None = None) -> bool:
        """Wzorzec z ramek jednego okrazenia. False, gdy brak dystansu."""
        samples = [(frame.lap_distance_m, frame.current_lap_ms, frame.sector)
                   for frame in frames
                   if frame.lap_distance_m is not None
                   and frame.current_lap_ms is not None]
        if len(samples) < 2:
            return False
        if lap_ms is None:
            lap_ms = max(item[1] for item in samples)
        self.set_reference(samples, lap_ms=lap_ms, lap_number=lap_number)
        return True

    def feed(self, frame) -> list[DeltaMessage]:
        """Jedna ramka telemetrii -> komunikaty."""
        return self.update(frame.lap_distance_m, frame.current_lap_ms,
                           sector=frame.sector, lap_number=frame.lap_number)

    def update(self, distance_m: float | None, time_ms: float | None,
               sector: int | None = None,
               lap_number: int | None = None) -> list[DeltaMessage]:
        """Nowa probka. Zwraca komunikaty (zwykle zero albo jeden na 50 m)."""
        messages: list[DeltaMessage] = []
        if distance_m is None or time_ms is None:
            return messages

        if self._lap_number is not None and lap_number is not None \
                and lap_number != self._lap_number:
            messages.extend(self.finish_lap())
        elif (self._last_distance is not None
              and distance_m < self._last_distance - self.step_m):
            messages.extend(self.finish_lap())

        self._lap_number = lap_number
        self._samples.append((float(distance_m), float(time_ms), sector))
        self._last_distance = float(distance_m)
        self._last_time = float(time_ms)

        section = int(float(distance_m) // self.step_m)
        if self._last_section is None:
            self._last_section = section
            if self.reference is None:
                self._pending_reference = True
                messages.append(DeltaMessage(
                    "info",
                    "Brak wzorca: to okrazenie zostanie wzorcem. "
                    f"Krok {self.step_m:.0f} m.", distance_m=float(distance_m)))
            return messages

        if section > self._last_section:
            self._last_section = section
            delta = self._delta_at(float(distance_m), float(time_ms))
            if delta is not None:
                key = sector if sector is not None else 0
                # `delta` jest narastajaca (tak jak na desce). Sektor dostaje
                # tylko roznice w swoim zakresie: koniec minus wejscie.
                if key != self._last_sector:
                    # domknij poprzedni sektor na tej granicy (granice sektorow
                    # nie musza lezec na siatce 50 m)
                    if self._last_sector is not None:
                        self._sector_delta[self._last_sector] = (
                            delta - self._sector_entry.get(self._last_sector, 0.0))
                    self._sector_entry[key] = delta
                self._sector_delta[key] = delta - self._sector_entry.get(key, 0.0)
                self._last_sector = key
                messages.append(DeltaMessage(
                    "section",
                    f"{delta / 1000:+.3f} s @ {distance_m:.0f} m",
                    delta_ms=delta, distance_m=float(distance_m), sector=sector))
        return messages

    def finish_lap(self) -> list[DeltaMessage]:
        """Zamknij okrazenie: podsumowanie sektorow i ewentualna zmiana wzorca."""
        messages: list[DeltaMessage] = []
        if not self._samples:
            return messages

        for sector, value in sorted(self._sector_delta.items()):
            if sector == 0:
                continue
            messages.append(DeltaMessage(
                "sector", f"Sektor {sector}: {value / 1000:+.3f} s",
                delta_ms=value, sector=sector))

        lap_ms = self._last_time
        faster = (self.reference_lap_ms is None or lap_ms is None
                  or lap_ms < self.reference_lap_ms)
        if self.reference is None or (faster and self.reference_lap_ms is not None):
            old = self.reference_lap_ms
            self.set_reference(self._samples, lap_ms=lap_ms,
                               lap_number=self._lap_number)
            if old is None:
                messages.append(DeltaMessage(
                    "reference", f"Wzorzec zapisany: {format_ms(lap_ms)}"))
            else:
                messages.append(DeltaMessage(
                    "reference",
                    f"Nowy wzorzec: {format_ms(lap_ms)} (bylo {format_ms(old)}, "
                    f"{-(lap_ms - old) / 1000:+.3f} s)"))

        self._samples = []
        self._sector_delta = {}
        self._sector_entry = {}
        self._last_sector = None
        self._last_section = None
        self._last_distance = None
        self._last_time = None
        return messages

    # --- wewnetrzne ---

    def _delta_at(self, distance_m: float, time_ms: float) -> float | None:
        if not self.reference:
            return None
        reference_time = _time_at(self.reference, distance_m)
        if reference_time is None:
            return None
        return reference_time - time_ms


def messages_for(frames, live: LiveDelta | None = None) -> list[DeltaMessage]:
    """Przepusc liste ramek przez LiveDelta (do testow i podgladu)."""
    live = live or LiveDelta()
    out = []
    for frame in frames:
        out.extend(live.feed(frame))
    out.extend(live.finish_lap())
    return out
