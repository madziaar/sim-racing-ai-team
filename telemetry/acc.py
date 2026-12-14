"""Adapter ACC (UDP Broadcasting API, domyslny port 9000).

Zrodlo formatu: kunos `ksBroadcastingNetwork` (SDK w instalacji ACC,
`sdk/broadcasting`) oraz opis w ACC Server Admin Handbook.

Wazne: to jest feed dla obserwatora. Nie ma w nim obrotow, gazu, hamulca,
temperatur opon ani paliwa - tych kanalow nie ma w protokole w zadnej wersji.
Predkosc, bieg, pozycja, czasy okrazen i delta - to jest.

Protokol: wysylamy pakiet rejestracji UDP na port gry (9000). Gra odpowiada
na ten sam adres i port nadawcy. Potem sama wysyla aktualizacje.
"""

from __future__ import annotations

import struct
import time

from .model import TelemetryFrame

# Wychodzace
MSG_REGISTER = 1
MSG_REQUEST_ENTRY_LIST = 10
MSG_REQUEST_TRACK_DATA = 11

# Przychodzace
IN_REGISTRATION_RESULT = 1
IN_REALTIME_UPDATE = 2
IN_REALTIME_CAR_UPDATE = 3
IN_ENTRY_LIST = 4
IN_ENTRY_LIST_CAR = 6
IN_TRACK_DATA = 5

# 4 = wersja potwierdzona na zywym ACC (2026). Starsze SDK mialo 2.
DEFAULT_PROTOCOL_VERSION = 4

INT32_MAX = 0x7FFFFFFF
CAR_LOCATIONS = {0: "none", 1: "track", 2: "pitlane", 3: "pitentry", 4: "pitexit"}


def build_registration(display_name: str = "Sim Racing AI Team",
                       connection_password: str = "",
                       update_interval_ms: int = 100,
                       command_password: str = "",
                       protocol_version: int = DEFAULT_PROTOCOL_VERSION) -> bytes:
    """Pakiet REGISTER_COMMAND_APPLICATION."""
    out = bytearray()
    out.append(MSG_REGISTER)
    out.append(protocol_version)
    out += _str(display_name)
    out += _str(connection_password)
    out += struct.pack("<i", update_interval_ms)
    out += _str(command_password)
    return bytes(out)


def _str(text: str) -> bytes:
    raw = text.encode("utf-8")
    return struct.pack("<H", len(raw)) + raw


class _Reader:
    def __init__(self, data: bytes, offset: int = 0) -> None:
        self.data = data
        self.pos = offset

    def u8(self) -> int:
        v = self.data[self.pos]
        self.pos += 1
        return v

    def u16(self) -> int:
        v = struct.unpack_from("<H", self.data, self.pos)[0]
        self.pos += 2
        return v

    def i32(self) -> int:
        v = struct.unpack_from("<i", self.data, self.pos)[0]
        self.pos += 4
        return v

    def f32(self) -> float:
        v = struct.unpack_from("<f", self.data, self.pos)[0]
        self.pos += 4
        return v

    def text(self) -> str:
        n = self.u16()
        raw = self.data[self.pos:self.pos + n]
        self.pos += n
        return raw.decode("utf-8", errors="replace")


class AccAdapter:
    """Czyta datagramy z ACC i zwraca ramki."""

    def __init__(self, driver_count_field: bool | None = None) -> None:
        # Niektore buildy dodaja bajt driverCount po driverIndex. None = wykryj
        # automatycznie po dlugosci datagramu.
        self.driver_count_field = driver_count_field
        self.connection_id: int | None = None
        self.registered = False
        self.track_name: str | None = None
        self.focused_car: int | None = None
        self.packets = 0
        self.dropped = 0
        self._session = (None, None)  # (air, track)
        self._best_session_lap: int | None = None

    # --- API ---

    def feed(self, data: bytes, source: str = "") -> list[TelemetryFrame]:
        if not data:
            self.dropped += 1
            return []
        self.packets += 1
        msg_type = data[0]

        if msg_type == IN_REGISTRATION_RESULT:
            self._registration_result(data)
        elif msg_type == IN_REALTIME_UPDATE:
            self._realtime_update(data)
        elif msg_type == IN_TRACK_DATA:
            self._track_data(data)
        elif msg_type == IN_REALTIME_CAR_UPDATE:
            return self._car_update(data, source)
        return []

    # --- parsowanie ---

    def _registration_result(self, data: bytes) -> None:
        r = _Reader(data, 1)
        self.connection_id = r.i32()
        success = r.u8() > 0
        r.u8()  # isReadonly (w SDK odwrocone, nie uzywamy)
        message = r.text()
        self.registered = success
        if not success:
            self.dropped += 1
            print(f"[acc] rejestracja odrzucona: {message!r}", flush=True)

    def _track_data(self, data: bytes) -> None:
        r = _Reader(data, 1)
        r.i32()  # connectionId
        self.track_name = r.text()

    def _realtime_update(self, data: bytes) -> None:
        r = _Reader(data, 1)
        r.u16()  # eventIndex
        r.u16()  # sessionIndex
        r.u8()   # sessionType
        r.u8()   # phase
        r.f32()  # sessionTime (ms)
        r.f32()  # sessionEndTime (ms)
        self.focused_car = r.i32()
        r.text()  # activeCameraSet
        r.text()  # activeCamera
        r.text()  # currentHudPage
        is_replay = r.u8() > 0
        if is_replay:
            r.f32()
            r.f32()
            r.i32()
        r.u16()  # timeOfDay
        air = r.u8()
        track = r.u8()
        self._session = (float(air), float(track))
        r.u8()  # clouds
        r.u8()  # rainLevel
        r.u8()  # wetness
        best = self._read_lap(r)
        if best:
            self._best_session_lap = best

    def _car_update(self, data: bytes, source: str) -> list[TelemetryFrame]:
        for has_count in self._layouts_to_try():
            frame = self._try_car_update(data, source, has_count)
            if frame is not None:
                if self.driver_count_field is None:
                    self.driver_count_field = has_count
                return [frame]
        self.dropped += 1
        return []

    def _layouts_to_try(self):
        if self.driver_count_field is None:
            return (False, True)
        return (self.driver_count_field,)

    def _try_car_update(self, data: bytes, source: str, has_count: bool):
        try:
            r = _Reader(data, 1)
            car_index = r.u16()
            driver_index = r.u16()
            if has_count:
                r.u8()  # driverCount
            gear_raw = r.u8()
            pos_x = r.f32()
            pos_y = r.f32()
            r.f32()  # yaw
            location = r.u8()
            kmh = r.u16()
            position = r.u16()
            r.u16()  # cupPosition
            r.u16()  # trackPosition
            spline = r.f32()
            laps = r.u16()
            delta = r.i32()
            best_lap = self._read_lap(r)
            last_lap = self._read_lap(r)
            current_lap = self._read_lap(r)
        except (struct.error, IndexError):
            return None

        # Kontrola: po odczytaniu wszystkich pol mamy byc dokladnie na koncu.
        if r.pos != len(data):
            return None

        del pos_x, pos_y, location, delta  # poza modelem; sa w surowym JSONL pozniej

        frame = TelemetryFrame(
            game="acc",
            received_at=time.time(),
            source=source,
            speed_kmh=float(kmh),
            gear=gear_raw - 1,          # -1 = wsteczny, 0 = luz
            position=position,
            lap_number=laps,
            track_position_pct=spline,
            current_lap_ms=current_lap,
            last_lap_ms=last_lap or self._best_session_lap,
            best_lap_ms=best_lap,
            air_temp_c=self._session[0],
            track_temp_c=self._session[1],
            car_index=car_index,
            is_focused=(self.focused_car == car_index) if self.focused_car is not None else None,
        )
        return frame

    @staticmethod
    def _read_lap(r: _Reader):
        """LapInfo: int32 czas, uint16 car, uint16 driver, uint8 liczba splitow,
        int32 split..., 4x uint8 flagi. Zwraca czas w ms albo None."""
        laptime = r.i32()
        r.u16()
        r.u16()
        splits = r.u8()
        seen = []
        for _ in range(splits):
            seen.append(r.i32())
        r.u8()  # isInvalid
        r.u8()  # isValidForBest
        r.u8()  # isOutlap
        r.u8()  # isInlap
        return None if laptime == INT32_MAX else laptime
