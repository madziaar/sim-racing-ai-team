"""Adapter GT7 — UDP, porty 33739 (heartbeat do konsoli) i 33740 (dane).

Konsola nie wysyla nic sama. Trzeba ja o to poprosic: jeden bajt `A` (albo `B`,
`~`, `C`) na port 33739 co ok. 1 s. Konsola odpowiada na port 33740 na naszym
komputerze, ok. 60 razy na sekunde. Bez heartbeatu strumien pada po ~1.6 s.

Caly pakiet jest szyfrowany Salsa20:
- klucz: pierwsze 32 bajty ASCII "Simulator Interface Packet GT7 ver 0.0",
- nonce: 4 bajty z offsetu 0x40 (jawne w datagramie) plus te same 4 bajty
  XOR stala zalezna od typu pakietu (A: 0xDEADBEAF, B i C: 0xDEADBEEF),
- po odszyfrowaniu pierwsze 4 bajty to magic 0x47375330 ("G7S0").

Zrodla i offsety: docs/gt7.md, docs/zrodla-danych.md.
"""

from __future__ import annotations

import struct
import time

from .model import TelemetryFrame
from .salsa20 import xor as salsa20_xor
from .sectors import SectorTracker, TrackLayout

KEY = b"Simulator Interface Packet GT7 ver 0.0"[:32]
MAGIC = 0x47375330

SEND_PORT = 33739       # heartbeat do konsoli
RECEIVE_PORT = 33740    # dane z konsoli

# Typ pakietu zaleznie od rozmiaru datagramu i stala XOR do nonce.
PACKET_TYPES = {
    296: ("A", 0xDEADBEAF),
    316: ("B", 0xDEADBEEF),
    344: ("~", 0x55FABB4F),
    368: ("C", 0xDEADBEEF),
}
XOR_CONSTANTS = (0xDEADBEAF, 0xDEADBEEF, 0x55FABB4F)

# Offsety wspolne dla pakietow A, B, C (potwierdzone w kilku parserach).
OFF_POS_X = 0x04
OFF_POS_Y = 0x08
OFF_POS_Z = 0x0C
OFF_RPM = 0x3C
OFF_FUEL = 0x44
OFF_FUEL_CAPACITY = 0x48
OFF_SPEED = 0x4C
OFF_TYRE_TEMP = (0x60, 0x64, 0x68, 0x6C)   # FL, FR, RL, RR
OFF_PACKET_ID = 0x70
OFF_LAP = 0x74
OFF_TOTAL_LAPS = 0x76
OFF_BEST_LAP = 0x78
OFF_LAST_LAP = 0x7C
OFF_RACE_POSITION = 0x84
OFF_FLAGS = 0x8E
OFF_GEAR = 0x90
OFF_THROTTLE = 0x91
OFF_BRAKE = 0x92
OFF_CAR_ID = 0x124

MIN_PACKET = 0x94   # minimalna dlugosc, zeby odczytac wszystkie pola modelu

GEAR_REVERSE = 0
GEAR_NEUTRAL = 15


def _signed_to_none(value: int) -> int | None:
    """GT7 zapisuje -1 (albo mniej), gdy wartosci jeszcze nie ma."""
    return None if value < 0 else value


def decrypt(datagram: bytes, xor_constant: int | None = None) -> bytes | None:
    """Odszyfrowuje datagram. Zwraca None, gdy magic sie nie zgadza."""
    if len(datagram) < 0x44:
        return None

    iv1 = int.from_bytes(datagram[0x40:0x44], "little")
    candidates = [xor_constant] if xor_constant else list(XOR_CONSTANTS)
    for const in candidates:
        nonce = (iv1 ^ const).to_bytes(4, "little") + iv1.to_bytes(4, "little")
        plain = salsa20_xor(datagram, KEY, nonce)
        if struct.unpack_from("<I", plain, 0)[0] == MAGIC:
            return plain
    return None


def fix_packet_end(packet: bytes) -> tuple[bytes, bool]:
    """Poprawia ostatni bajt pakietu.

    GT7 konczy pakiet bajtem 0x80. Czasem na koncu trafia mala wartosc
    (0x00-0x09) — wtedy ustawiamy 0x80. Zmieniamy tylko ten jeden bajt;
    zaden odczytywany przez nas offset nie lezy na koncu pakietu, wiec
    wartosci telemetrii zostaja nietkniete.
    """
    if not packet:
        return packet, False
    last = packet[-1]
    if 0x00 <= last <= 0x09:
        return packet[:-1] + b"\x80", True
    return packet, False


class GT7Adapter:
    """Zamienia datagramy GT7 na `TelemetryFrame`."""

    def __init__(self, layout: TrackLayout | None = None) -> None:
        self.layout = layout
        self.tracker = SectorTracker(layout) if layout else None
        self.packets = 0
        self.dropped = 0
        self.decode_errors = 0
        self.end_fixes = 0
        self.packet_format: str | None = None
        self._last_packet_id: int | None = None

    # --- API ---

    def feed(self, datagram: bytes, source: str = "",
             now: float | None = None) -> list[TelemetryFrame]:
        packet_format, constant = PACKET_TYPES.get(len(datagram), (None, None))
        plain = decrypt(datagram, constant)
        if plain is None:
            self.decode_errors += 1
            return []

        plain, fixed = fix_packet_end(plain)
        if fixed:
            self.end_fixes += 1

        if len(plain) < MIN_PACKET:
            self.dropped += 1
            return []

        packet_id = struct.unpack_from("<i", plain, OFF_PACKET_ID)[0]
        if not self._accept_packet_id(packet_id):
            self.dropped += 1
            return []

        self.packets += 1
        self.packet_format = packet_format or self.packet_format
        return [self._build_frame(plain, source, time.time() if now is None else now)]

    # --- wewnetrzne ---

    def _accept_packet_id(self, packet_id: int) -> bool:
        """Odrzuca duplikaty i pakiety poza kolejnoscia. Nowa sesja = nowy licznik."""
        last = self._last_packet_id
        if last is not None:
            if packet_id == last:
                return False
            if packet_id < last:
                # duzy spadek = nowa sesja (licznik zaczyna od nowa)
                if last - packet_id < 600:
                    return False
        self._last_packet_id = packet_id
        return True

    def _build_frame(self, plain: bytes, source: str, received: float) -> TelemetryFrame:
        def f32(offset: int) -> float:
            return struct.unpack_from("<f", plain, offset)[0]

        gear_raw = plain[OFF_GEAR] & 0x0F
        if gear_raw == GEAR_REVERSE:
            gear: int | None = -1
        elif gear_raw == GEAR_NEUTRAL:
            gear = 0
        else:
            gear = gear_raw

        lap = struct.unpack_from("<h", plain, OFF_LAP)[0]
        position = struct.unpack_from("<h", plain, OFF_RACE_POSITION)[0]

        frame = TelemetryFrame(
            game="gt7",
            received_at=received,
            source=source,
            speed_kmh=f32(OFF_SPEED) * 3.6,
            throttle=plain[OFF_THROTTLE] / 255.0,
            brake=plain[OFF_BRAKE] / 255.0,
            gear=gear,
            rpm=int(f32(OFF_RPM)),
            position=_signed_to_none(position),
            lap_number=_signed_to_none(lap),
            best_lap_ms=_signed_to_none(struct.unpack_from("<i", plain, OFF_BEST_LAP)[0]),
            last_lap_ms=_signed_to_none(struct.unpack_from("<i", plain, OFF_LAST_LAP)[0]),
            tyre_temp_c=tuple(f32(offset) for offset in OFF_TYRE_TEMP),
            tyre_compound=None,      # GT7 nie wysyla mieszanki
            tyre_age_laps=None,      # GT7 nie wysyla zuzycia opon
            fuel_l=f32(OFF_FUEL),
            pos_x=f32(OFF_POS_X),
            pos_y=f32(OFF_POS_Y),
            pos_z=f32(OFF_POS_Z),
            is_focused=True,
            car_index=None,
        )

        if self.tracker is not None:
            self.tracker.update(received * 1000.0, x=frame.pos_x, z=frame.pos_z)
            frame.sector = self.tracker.sector
            for sector in (1, 2, 3):
                value = self.tracker.sector_time(sector)
                if value is not None:
                    setattr(frame, f"sector{sector}_ms", int(round(value)))

        return frame
