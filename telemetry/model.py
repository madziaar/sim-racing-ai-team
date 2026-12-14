"""Wspolny model danych dla wszystkich gier.

Kazda gra ma inny zestaw pol. Tu jest jeden `TelemetryFrame`. Pole, ktorego
gra nie wysyla, zostaje `None` (w CSV pusty string). Dzieki temu dalsze role
(inzynier, analityk, coach) czytaja jeden format, a nie trzy.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, fields
from datetime import datetime
from pathlib import Path

# Kolejnosc kol z opon: przod-lewo, przod-prawo, tyl-lewo, tyl-prawo.
WHEEL_ORDER = ("fl", "fr", "rl", "rr")


@dataclass
class TelemetryFrame:
    """Jedna probka telemetrii."""

    game: str                      # "f1_24" | "acc"
    received_at: float             # czas odebrania, unix timestamp
    source: str = ""               # IP nadawcy (konsola lub PC z gra)
    session_time: float | None = None

    speed_kmh: float | None = None
    throttle: float | None = None  # 0..1
    brake: float | None = None     # 0..1
    steer: float | None = None     # -1..1
    gear: int | None = None        # -1 = wsteczny, 0 = luz
    rpm: int | None = None

    position: int | None = None
    lap_number: int | None = None
    lap_distance_m: float | None = None
    track_position_pct: float | None = None
    pos_x: float | None = None     # polozenie w swiecie gry, metry (GT7)
    pos_y: float | None = None
    pos_z: float | None = None

    current_lap_ms: int | None = None
    last_lap_ms: int | None = None
    best_lap_ms: int | None = None
    sector: int | None = None          # aktualnie przejezdzany sektor, 1..3
    sector1_ms: int | None = None
    sector2_ms: int | None = None
    sector3_ms: int | None = None

    tyre_temp_c: tuple | None = None   # (FL, FR, RL, RR) w stopniach C
    tyre_compound: str | None = None
    tyre_age_laps: int | None = None

    fuel_l: float | None = None
    fuel_laps: float | None = None
    ers_store_j: float | None = None        # energia w magazynie ERS, dzule (F1 24)
    ers_deployed_lap_j: float | None = None # ERS uzyty na tym okrazeniu, dzule
    rain_intensity: float | None = None  # 0 = sucho, 1 = ulewa (0.5 = lekki deszcz)
    flag: str | None = None             # yellow / sc / vsc / green / blue / red / none
    air_temp_c: float | None = None
    track_temp_c: float | None = None

    car_index: int | None = None
    is_focused: bool | None = None

    # --- zapis ---

    @staticmethod
    def csv_header() -> list[str]:
        return [f.name for f in fields(TelemetryFrame)]

    def to_row(self) -> list[str]:
        """Wartosci w kolejnosci `csv_header()`."""
        out = []
        for f in fields(TelemetryFrame):
            value = getattr(self, f.name)
            if value is None:
                out.append("")
            elif isinstance(value, tuple):
                out.append(";".join(_fmt(v) for v in value))
            elif isinstance(value, bool):
                out.append("1" if value else "0")
            elif isinstance(value, float):
                out.append(_fmt(value))
            else:
                out.append(str(value))
        return out

    def to_json(self) -> str:
        return json.dumps(self.as_dict(), ensure_ascii=False)

    def as_dict(self) -> dict:
        data = {}
        for f in fields(TelemetryFrame):
            value = getattr(self, f.name)
            if isinstance(value, tuple):
                value = list(value)
            data[f.name] = value
        return data


def _fmt(value: float) -> str:
    """Krotki, stabilny zapis liczby zmiennoprzecinkowej."""
    return f"{value:.4f}".rstrip("0").rstrip(".")


class Recorder:
    """Zapis ramek do CSV i JSONL (dwa pliki, ten sam strumien danych)."""

    def __init__(self, out_dir: str = "data", game: str = "telemetry",
                 name: str | None = None, echo: bool = True):
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        base = Path(out_dir) / f"{name or game}_{stamp}"
        base.parent.mkdir(parents=True, exist_ok=True)
        self.csv_path = base.with_name(base.name + ".csv")
        self.jsonl_path = base.with_name(base.name + ".jsonl")
        self._csv = self.csv_path.open("w", encoding="utf-8", newline="")
        self._jsonl = self.jsonl_path.open("w", encoding="utf-8")
        self._csv.write(",".join(TelemetryFrame.csv_header()) + "\n")
        self._csv.flush()
        self.echo = echo
        self.count = 0
        self.last_frame: TelemetryFrame | None = None

    def write(self, frame: TelemetryFrame) -> None:
        self._csv.write(",".join(frame.to_row()) + "\n")
        self._csv.flush()
        self._jsonl.write(frame.to_json() + "\n")
        self._jsonl.flush()
        self.count += 1
        self.last_frame = frame
        if self.echo:
            print(summarize(frame), flush=True)

    def close(self) -> None:
        self._csv.close()
        self._jsonl.close()

    def __enter__(self) -> "Recorder":
        return self

    def __exit__(self, *exc) -> None:
        self.close()


def summarize(frame: TelemetryFrame) -> str:
    """Jedna linia na probke - do podgladu w terminalu."""
    def num(value, unit="", digits=0):
        if value is None:
            return "-"
        return f"{value:.{digits}f}{unit}"

    return (
        f"[{frame.game}] {num(frame.speed_kmh, 'km/h')} "
        f"bieg {num(frame.gear)} {num(frame.rpm, 'rpm')} "
        f"gaz {num(frame.throttle, digits=2)} ham {num(frame.brake, digits=2)} "
        f"okr. {num(frame.lap_number)} sektor {num(frame.sector)} "
        f"czas {num(frame.current_lap_ms, 'ms')} paliwo {num(frame.fuel_l, 'L', 1)}"
        + (f" ERS {frame.ers_store_j / 1000:.0f}kJ" if frame.ers_store_j is not None else "")
    )
