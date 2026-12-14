"""Adapter F1 24 (UDP, format pakietow 2024, domyslny port 20777).

Zrodlo formatu: specyfikacja EA "F1 24 UDP Specification" i dolaczony plik
"F1 24 Telemetry Output Structures.txt" (forums.ea.com). Wszystko little
endian, bez paddingu (`#pragma pack`).

Ten adapter czyta tylko 4 typy pakietow. Reszta (Motion, Event, Participants,
CarSetups, ...) jest pomijana, bo nie jest potrzebna do wspolnego modelu.
"""

from __future__ import annotations

import struct
import time

from .model import TelemetryFrame

HEADER_FMT = "<HBBBBBQfIIBB"
HEADER_SIZE = struct.calcsize(HEADER_FMT)  # 29

CAR_TELEMETRY_SIZE = 60
LAP_DATA_SIZE = 57
CAR_STATUS_SIZE = 55

PID_SESSION = 1
PID_LAP_DATA = 2
PID_CAR_TELEMETRY = 6
PID_CAR_STATUS = 7

PACKET_MIN_SIZE = {
    PID_SESSION: 753,
    PID_LAP_DATA: 1285,
    PID_CAR_TELEMETRY: 1352,
    PID_CAR_STATUS: 1239,
}

# Format "2024" (to wysyla F1 24, a F1 25 po ustawieniu UDP Format = 2024).
SUPPORTED_FORMATS = (2024,)

# m_tyresSurfaceTemperature / m_tyresInnerTemperature sa w kolejnosci RL, RR, FL, FR.
_F1_TO_FL_FR_RL_RR = (2, 3, 0, 1)

# m_weather z pakietu Session (bajt 29) -> nasza skala deszczu 0..1.
# Enuma gry nie zmieniamy: 3 = lekki deszcz, 4 = ulewa, 5 = burza.
RAIN_BY_WEATHER = {0: 0.0, 1: 0.0, 2: 0.0, 3: 0.5, 4: 1.0, 5: 1.0}

# Car Status, offset 28: m_vehicleFiaFlags (i8).
FIA_FLAGS = {-1: None, 0: "none", 1: "green", 2: "blue", 3: "yellow", 4: "red"}

# Session, offset 153: m_safetyCarStatus (u8).
SAFETY_CAR = {0: None, 1: "sc", 2: "vsc", 3: "sc"}

# m_actualTyreCompound / m_visualTyreCompound (dodatek do specyfikacji).
TYRE_COMPOUNDS = {
    7: "Inter",
    8: "Wet",
    9: "Dry",
    16: "C5",
    17: "C4",
    18: "C3",
    19: "C2",
    20: "C1",
}


class F1UdpAdapter:
    """Skleja strumien pakietow F1 24 w ramki `TelemetryFrame`.

    Pojedynczy datagram to jeden pakiet. Ramke emitujemy, gdy przyjdzie
    pakiet Car Telemetry (6), bo to on niesie predkosc, gaz, hamulec i biegi.
    Dane z Lap Data (2) i Car Status (7) sa doklejane z pamieci adaptera.
    """

    def __init__(self) -> None:
        self.player_index = 0
        self.packets = 0
        self.dropped = 0
        # m_sessionUID ma 64 bity (naglowek, offset 7). Czytanie 32 bitow
        # przesuwa wszystkie dalsze offsety o 4 bajty i tworzy falszywe sesje.
        self.session_uid: int | None = None
        self.session_ids: set[int] = set()
        self._lap: tuple | None = None        # (current, last, s1, s2, sector, pos, lapnum, dist)
        self._status: tuple | None = None     # (fuel, cap, fuel_laps, compound, age, ers_j, ers_lap_j)
        self._session: tuple | None = None    # (air, track, rain)
        self._session_time = 0.0
        # Linie sektorów: pakiet Session podaje, gdzie zaczyna sie sektor 2 i 3.
        self.lap_length_m: float | None = None
        self.sector2_start_m: float | None = None
        self.sector3_start_m: float | None = None
        self._last_lap_ms: int | None = None
        self._best_lap_ms: int | None = None

    # --- API ---

    def feed(self, data: bytes, source: str = "") -> list[TelemetryFrame]:
        if len(data) < HEADER_SIZE:
            self.dropped += 1
            return []

        (packet_format, _year, _maj, _min, _pver, packet_id,
         session_uid, session_time, _frame, _oframe, player, _sec) = struct.unpack_from(HEADER_FMT, data, 0)

        if packet_format not in SUPPORTED_FORMATS:
            self.dropped += 1
            return []

        need = PACKET_MIN_SIZE.get(packet_id)
        if need is not None and len(data) < need:
            self.dropped += 1
            return []

        self.packets += 1
        self.player_index = player
        self.session_uid = session_uid
        self.session_ids.add(session_uid)
        self._session_time = session_time

        if packet_id == PID_SESSION:
            self._parse_session(data)
        elif packet_id == PID_LAP_DATA:
            self._parse_lap(data)
        elif packet_id == PID_CAR_STATUS:
            self._parse_status(data)
        elif packet_id == PID_CAR_TELEMETRY:
            return self._parse_telemetry(data, source)
        return []

    # --- parsowanie ---

    def _parse_session(self, data: bytes) -> None:
        # Offsety z sesyjnego pakietu: 29 = weather, 30 = track, 31 = air.
        weather = struct.unpack_from("<B", data, 29)[0]
        track = struct.unpack_from("<b", data, 30)[0]
        air = struct.unpack_from("<b", data, 31)[0]
        rain = RAIN_BY_WEATHER.get(weather)
        # 153 = m_safetyCarStatus: 0 brak, 1 SC, 2 VSC, 3 okrazenie formujace.
        safety = struct.unpack_from("<B", data, 153)[0]
        self._session = (float(air), float(track), rain, SAFETY_CAR.get(safety))
        # 33 = dlugosc toru (u16), 745 i 749 = start sektora 2 i 3 (f32, metry).
        if len(data) >= 753:
            self.lap_length_m = float(struct.unpack_from("<H", data, 33)[0])
            self.sector2_start_m = struct.unpack_from("<f", data, 745)[0]
            self.sector3_start_m = struct.unpack_from("<f", data, 749)[0]

    def layout(self, name: str = "f1_24") -> "TrackLayout | None":
        """Uklad sektorów z danych gry. None, dopóki nie przyszedl pakiet Session."""
        if None in (self.lap_length_m, self.sector2_start_m, self.sector3_start_m):
            return None
        from .sectors import layout_from_sector_starts
        return layout_from_sector_starts(name, self.lap_length_m,
                                         self.sector2_start_m, self.sector3_start_m)

    def _parse_lap(self, data: bytes) -> None:
        base = HEADER_SIZE + self.player_index * LAP_DATA_SIZE
        if base + LAP_DATA_SIZE > len(data):
            return
        current = struct.unpack_from("<I", data, base + 4)[0]
        last = struct.unpack_from("<I", data, base + 0)[0]
        s1_ms = struct.unpack_from("<H", data, base + 8)[0]
        s1_min = struct.unpack_from("<B", data, base + 10)[0]
        s2_ms = struct.unpack_from("<H", data, base + 11)[0]
        s2_min = struct.unpack_from("<B", data, base + 13)[0]
        lap_dist = struct.unpack_from("<f", data, base + 20)[0]
        pos = struct.unpack_from("<B", data, base + 32)[0]
        lap_num = struct.unpack_from("<B", data, base + 33)[0]
        sector = struct.unpack_from("<B", data, base + 36)[0] + 1

        s1 = s1_ms + s1_min * 60000 if (s1_ms or s1_min) else None
        s2 = s2_ms + s2_min * 60000 if (s2_ms or s2_min) else None

        if last:
            self._last_lap_ms = last
            best = self._best_lap_ms
            if best is None or last < best:
                self._best_lap_ms = last

        self._lap = (current, s1, s2, sector, pos, lap_num, lap_dist)

    def _parse_status(self, data: bytes) -> None:
        base = HEADER_SIZE + self.player_index * CAR_STATUS_SIZE
        if base + CAR_STATUS_SIZE > len(data):
            return
        fuel = struct.unpack_from("<f", data, base + 5)[0]
        fuel_cap = struct.unpack_from("<f", data, base + 9)[0]
        fuel_laps = struct.unpack_from("<f", data, base + 13)[0]
        compound = struct.unpack_from("<B", data, base + 25)[0]
        age = struct.unpack_from("<B", data, base + 27)[0]
        # ERS: 37 = m_ersStoreEnergy (f32, J), 46 = m_ersDeployedThisLap (f32, J).
        ers_j = struct.unpack_from("<f", data, base + 37)[0]
        ers_lap_j = struct.unpack_from("<f", data, base + 46)[0]
        fia_flag = struct.unpack_from("<b", data, base + 28)[0]
        self._status = (fuel, fuel_cap, fuel_laps, compound, age, ers_j,
                        ers_lap_j, fia_flag)

    def _parse_telemetry(self, data: bytes, source: str) -> list[TelemetryFrame]:
        base = HEADER_SIZE + self.player_index * CAR_TELEMETRY_SIZE
        if base + CAR_TELEMETRY_SIZE > len(data):
            return []

        (speed, throttle, steer, brake, _clutch, gear, rpm, _drs,
         _rev_pct, _rev_bits) = struct.unpack_from("<HfffBbhBBH", data, base)

        brake_temps = struct.unpack_from("<4H", data, base + 22)
        surface_temps = struct.unpack_from("<4B", data, base + 30)
        inner_temps = struct.unpack_from("<4B", data, base + 34)
        engine_temp, = struct.unpack_from("<H", data, base + 38)
        pressures = struct.unpack_from("<4f", data, base + 40)

        del brake_temps, pressures, engine_temp  # w modelu nieuzywane (sa w JSONL surowym pozniej)

        temps = [float(surface_temps[i]) if surface_temps[i] else float(inner_temps[i])
                 for i in _F1_TO_FL_FR_RL_RR]
        tyre_temp = tuple(temps)

        frame = TelemetryFrame(
            game="f1_24",
            received_at=time.time(),
            source=source,
            session_time=round(self._session_time, 3),
            speed_kmh=float(speed),
            throttle=throttle,
            brake=brake,
            steer=steer,
            gear=int(gear),
            rpm=int(rpm),
            tyre_temp_c=tyre_temp,
            air_temp_c=self._session[0] if self._session else None,
            track_temp_c=self._session[1] if self._session else None,
            rain_intensity=self._session[2] if self._session else None,
            best_lap_ms=self._best_lap_ms,
            last_lap_ms=self._last_lap_ms,
            car_index=self.player_index,
            is_focused=True,
        )

        if self._lap:
            current, s1, s2, sector, pos, lap_num, lap_dist = self._lap
            frame.current_lap_ms = current
            frame.sector1_ms = s1
            frame.sector2_ms = s2
            frame.sector = sector
            frame.position = pos
            frame.lap_number = lap_num
            frame.lap_distance_m = lap_dist
            if current and s1 and s2 and current > s1 + s2:
                frame.sector3_ms = current - s1 - s2

        if self._session:
            frame.flag = self._session[3]

        if self._status:
            fuel, _cap, fuel_laps, compound, age, ers_j, ers_lap_j, fia_flag = self._status
            if frame.flag is None:
                frame.flag = FIA_FLAGS.get(fia_flag)
            frame.fuel_l = fuel
            frame.fuel_laps = fuel_laps if fuel_laps > 0 else None
            frame.tyre_compound = TYRE_COMPOUNDS.get(compound, f"id={compound}")
            frame.tyre_age_laps = age
            frame.ers_store_j = ers_j
            frame.ers_deployed_lap_j = ers_lap_j

        return [frame]
