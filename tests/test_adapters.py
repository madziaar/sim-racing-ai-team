"""Testy adapterow: budujemy poprawne pakiety UDP i sprawdzamy parsowanie.

Nie jest potrzebna zadna gra ani siec. Uruchomienie:

    python -m unittest discover -s tests -t . -v
"""

from __future__ import annotations

import json
import struct
import tempfile
import unittest
from pathlib import Path

from telemetry.acc import AccAdapter, build_registration
from telemetry.f1_24 import (CAR_STATUS_SIZE, CAR_TELEMETRY_SIZE, F1UdpAdapter,
                             HEADER_FMT, HEADER_SIZE, LAP_DATA_SIZE)
from telemetry.model import Recorder, TelemetryFrame

CAR_COUNT = 22
PLAYER = 0


# --- budowa pakietow F1 24 ---

def f1_header(packet_id: int, player: int = 0, packet_format: int = 2024,
              session_time: float = 12.5) -> bytes:
    return struct.pack(HEADER_FMT, packet_format, 24, 1, 8, 1, packet_id,
                       0x0123456789ABCDEF, session_time, 100, 100, player, 255)


def f1_telemetry_packet(speed=287, throttle=0.85, brake=0.0, gear=6, rpm=11400,
                        player: int = 0,
                        surface=(90, 92, 96, 98)) -> bytes:
    """surface w kolejnosci pakietu: RL, RR, FL, FR."""
    buf = bytearray(HEADER_SIZE + CAR_COUNT * CAR_TELEMETRY_SIZE + 3)
    buf[0:HEADER_SIZE] = f1_header(6, player)
    for car in range(CAR_COUNT):
        base = HEADER_SIZE + car * CAR_TELEMETRY_SIZE
        values = (0, 0.0, 0.0, 0.0, 0, 0, 0, 0, 0, 0,
                  *(0, 0, 0, 0), *(0, 0, 0, 0), *(0, 0, 0, 0),
                  0, *(0.0, 0.0, 0.0, 0.0), *(0, 0, 0, 0))
        struct.pack_into("<HfffBbhBBH4H4B4BH4f4B", buf, base, *values)
    base = HEADER_SIZE + player * CAR_TELEMETRY_SIZE
    struct.pack_into("<HfffBbhBBH4H4B4BH4f4B", buf, base,
                     speed, throttle, -0.12, brake, 0, gear, rpm, 1, 55, 0b101,
                     *(620, 630, 610, 640), *surface, *(110, 112, 105, 108),
                     98, *(22.4, 22.6, 21.9, 22.1), *(0, 0, 0, 0))
    return bytes(buf)


def f1_lap_packet(current_ms=61234, last_ms=83500, s1_ms=28500, s2_ms=30000,
                  position=4, lap=12, sector=1, distance=1234.5,
                  player: int = 0) -> bytes:
    buf = bytearray(HEADER_SIZE + CAR_COUNT * LAP_DATA_SIZE + 2)
    buf[0:HEADER_SIZE] = f1_header(2, player)
    base = HEADER_SIZE + player * LAP_DATA_SIZE
    struct.pack_into("<I", buf, base + 0, last_ms)
    struct.pack_into("<I", buf, base + 4, current_ms)
    struct.pack_into("<H", buf, base + 8, s1_ms)
    buf[base + 10] = 0
    struct.pack_into("<H", buf, base + 11, s2_ms)
    buf[base + 13] = 0
    struct.pack_into("<f", buf, base + 20, distance)
    buf[base + 32] = position
    buf[base + 33] = lap
    buf[base + 36] = sector
    return bytes(buf)


def f1_status_packet(fuel=42.5, capacity=110.0, fuel_laps=8.4,
                     compound=18, age=6, player: int = 0,
                     ers_j=0.0, ers_lap_j=0.0, fia_flag=0) -> bytes:
    buf = bytearray(HEADER_SIZE + CAR_COUNT * CAR_STATUS_SIZE)
    buf[0:HEADER_SIZE] = f1_header(7, player)
    base = HEADER_SIZE + player * CAR_STATUS_SIZE
    struct.pack_into("<f", buf, base + 5, fuel)
    struct.pack_into("<f", buf, base + 9, capacity)
    struct.pack_into("<f", buf, base + 13, fuel_laps)
    buf[base + 25] = compound
    buf[base + 27] = age
    struct.pack_into("<f", buf, base + 37, ers_j)
    struct.pack_into("<f", buf, base + 46, ers_lap_j)
    struct.pack_into("<b", buf, base + 28, fia_flag)
    return bytes(buf)


def f1_session_packet(air=24, track=37, lap_length=None,
                      sector2_start=None, sector3_start=None) -> bytes:
    buf = bytearray(29 + 724)  # 753 bajty
    buf[0:HEADER_SIZE] = f1_header(1)
    buf[29] = 0        # weather
    struct.pack_into("<b", buf, 30, track)
    struct.pack_into("<b", buf, 31, air)
    if lap_length is not None:
        struct.pack_into("<H", buf, 33, lap_length)
    if sector2_start is not None:
        struct.pack_into("<f", buf, 745, sector2_start)
    if sector3_start is not None:
        struct.pack_into("<f", buf, 749, sector3_start)
    return bytes(buf)


# --- budowa pakietow ACC ---

def acc_lap(ms: int, splits=(0, 0, 0)) -> bytes:
    out = struct.pack("<iHHB", ms, 0, 0, len(splits))
    for split in splits:
        out += struct.pack("<i", split)
    out += bytes((0, 1, 0, 0))  # isInvalid, isValidForBest, isOutlap, isInlap
    return out


def acc_car_update(car=4, driver=0, gear_raw=4, kmh=187, position=5, laps=7,
                   spline=0.42, best=90000, last=91000, current=40000,
                   driver_count=None) -> bytes:
    out = bytearray([3])
    out += struct.pack("<HH", car, driver)
    if driver_count is not None:
        out.append(driver_count)
    out.append(gear_raw)
    out += struct.pack("<fff", 1.5, -2.5, 0.7)
    out.append(1)                                 # carLocation = track
    out += struct.pack("<H", kmh)
    out += struct.pack("<H", position)            # position
    out += struct.pack("<H", position)            # cupPosition
    out += struct.pack("<H", 9)                   # trackPosition
    out += struct.pack("<f", spline)
    out += struct.pack("<H", laps)
    out += struct.pack("<i", -250)                # delta ms
    out += acc_lap(best) + acc_lap(last) + acc_lap(current)
    return bytes(out)


def acc_registration_result(connection_id=7, success=True, message="") -> bytes:
    raw = message.encode()
    return (bytes([1]) + struct.pack("<i", connection_id)
            + bytes([1 if success else 0, 0])
            + struct.pack("<H", len(raw)) + raw)


def acc_track_data(name="monza") -> bytes:
    raw = name.encode()
    out = bytearray([5])
    out += struct.pack("<i", 7)
    out += struct.pack("<H", len(raw)) + raw
    out += struct.pack("<i", 1)      # trackId
    out += struct.pack("<i", 5793)   # trackMeters
    out.append(0)                    # cameraSets
    out.append(0)                    # hudPages
    return bytes(out)


class TestF1Adapter(unittest.TestCase):
    def test_packet_sizes_match_spec(self):
        self.assertEqual(HEADER_SIZE, 29)
        self.assertEqual(struct.calcsize("<HfffBbhBBH4H4B4BH4f4B"), CAR_TELEMETRY_SIZE)
        self.assertEqual(len(f1_telemetry_packet()), 1352)
        self.assertEqual(len(f1_lap_packet()), 1285)
        self.assertEqual(len(f1_status_packet()), 1239)
        self.assertEqual(len(f1_session_packet()), 753)

    def test_full_frame_from_three_packets(self):
        adapter = F1UdpAdapter()
        self.assertEqual(adapter.feed(f1_session_packet(air=24, track=37)), [])
        self.assertEqual(adapter.feed(f1_lap_packet()), [])
        self.assertEqual(adapter.feed(f1_status_packet()), [])
        frames = adapter.feed(f1_telemetry_packet())

        self.assertEqual(len(frames), 1)
        f = frames[0]
        self.assertEqual(f.game, "f1_24")
        self.assertAlmostEqual(f.speed_kmh, 287.0)
        self.assertAlmostEqual(f.throttle, 0.85, places=5)
        self.assertAlmostEqual(f.brake, 0.0)
        self.assertAlmostEqual(f.steer, -0.12, places=5)
        self.assertEqual(f.gear, 6)
        self.assertEqual(f.rpm, 11400)
        # pakiet: RL, RR, FL, FR -> model: FL, FR, RL, RR
        self.assertEqual(f.tyre_temp_c, (96.0, 98.0, 90.0, 92.0))
        self.assertEqual(f.current_lap_ms, 61234)
        self.assertEqual(f.last_lap_ms, 83500)
        self.assertEqual(f.best_lap_ms, 83500)
        self.assertEqual(f.sector1_ms, 28500)
        self.assertEqual(f.sector2_ms, 30000)
        self.assertEqual(f.sector3_ms, 61234 - 28500 - 30000)
        self.assertEqual(f.sector, 2)          # w pakiecie 1 -> sektor 2
        self.assertEqual(f.position, 4)
        self.assertEqual(f.lap_number, 12)
        self.assertAlmostEqual(f.lap_distance_m, 1234.5, places=2)
        self.assertAlmostEqual(f.fuel_l, 42.5, places=5)
        self.assertAlmostEqual(f.fuel_laps, 8.4, places=5)
        self.assertEqual(f.tyre_compound, "C3")
        self.assertEqual(f.tyre_age_laps, 6)
        self.assertEqual(f.air_temp_c, 24.0)
        self.assertEqual(f.track_temp_c, 37.0)

    def test_reads_player_car_index(self):
        adapter = F1UdpAdapter()
        frames = adapter.feed(f1_telemetry_packet(player=3, speed=101))
        self.assertEqual(len(frames), 1)
        self.assertEqual(frames[0].car_index, 3)
        self.assertAlmostEqual(frames[0].speed_kmh, 101.0)

    def test_rejects_short_and_foreign_packets(self):
        adapter = F1UdpAdapter()
        self.assertEqual(adapter.feed(b"\x00" * 10), [])
        self.assertEqual(adapter.feed(f1_header(6, packet_format=2023) + b"\x00" * 1400), [])
        self.assertEqual(adapter.feed(f1_header(6) + b"\x00" * 100), [])  # za krotki
        self.assertGreaterEqual(adapter.dropped, 3)


class TestAccAdapter(unittest.TestCase):
    def test_registration_bytes(self):
        packet = build_registration("Test", "", 100, "", protocol_version=4)
        self.assertEqual(packet[0], 1)          # REGISTER_COMMAND_APPLICATION
        self.assertEqual(packet[1], 4)          # wersja protokolu
        self.assertEqual(packet[2:4], struct.pack("<H", 4))   # dlugosc "Test"
        self.assertEqual(packet[4:8], b"Test")
        self.assertEqual(packet[8:10], b"\x00\x00")           # pusty haslo
        self.assertEqual(packet[10:14], struct.pack("<i", 100))

    def test_registration_result_then_car_update(self):
        adapter = AccAdapter()
        self.assertEqual(adapter.feed(acc_registration_result(7)), [])
        self.assertTrue(adapter.registered)
        self.assertEqual(adapter.connection_id, 7)

        frames = adapter.feed(acc_car_update(), source="192.168.1.50")
        self.assertEqual(len(frames), 1)
        f = frames[0]
        self.assertEqual(f.game, "acc")
        self.assertAlmostEqual(f.speed_kmh, 187.0)
        self.assertEqual(f.gear, 3)              # 4 w pakiecie -> 3 (raw - 1)
        self.assertEqual(f.position, 5)
        self.assertEqual(f.lap_number, 7)
        self.assertAlmostEqual(f.track_position_pct, 0.42, places=5)
        self.assertEqual(f.current_lap_ms, 40000)
        self.assertEqual(f.last_lap_ms, 91000)
        self.assertEqual(f.best_lap_ms, 90000)
        self.assertEqual(f.car_index, 4)
        self.assertEqual(f.source, "192.168.1.50")
        # Broadcasting API nie ma tych kanalow - musza zostac puste.
        self.assertIsNone(f.rpm)
        self.assertIsNone(f.throttle)
        self.assertIsNone(f.brake)
        self.assertIsNone(f.tyre_temp_c)
        self.assertIsNone(f.fuel_l)

    def test_accepts_layout_with_driver_count_byte(self):
        adapter = AccAdapter()
        frames = adapter.feed(acc_car_update(kmh=201, driver_count=1))
        self.assertEqual(len(frames), 1)
        self.assertAlmostEqual(frames[0].speed_kmh, 201.0)
        self.assertIs(adapter.driver_count_field, True)

    def test_realtime_update_sets_focus_and_temps(self):
        adapter = AccAdapter()
        out = bytearray([2])
        out += struct.pack("<HH", 0, 0)      # eventIndex, sessionIndex
        out += bytes([3, 4])                 # sessionType, phase
        out += struct.pack("<ff", 1000.0, 600000.0)
        out += struct.pack("<i", 4)          # focusedCarIndex
        for _ in range(3):                   # cameraSet, camera, hudPage
            out += struct.pack("<H", 0)
        out += bytes([0])                    # isReplayPlaying
        out += struct.pack("<H", 1200)       # timeOfDay
        out += bytes([22, 31, 0, 0, 0])      # ambient, track, clouds, rain, wetness
        out += acc_lap(89000)
        frames = adapter.feed(acc_track_data("monza") + b"")
        self.assertEqual(frames, [])
        self.assertEqual(adapter.track_name, "monza")
        adapter.feed(bytes(out))
        frames = adapter.feed(acc_car_update(car=4))
        self.assertEqual(len(frames), 1)
        self.assertTrue(frames[0].is_focused)
        self.assertEqual(frames[0].air_temp_c, 22.0)
        self.assertEqual(frames[0].track_temp_c, 31.0)

    def test_rejects_garbage(self):
        adapter = AccAdapter()
        self.assertEqual(adapter.feed(b""), [])
        self.assertEqual(adapter.feed(b"\x03\x04\x05"), [])
        self.assertEqual(adapter.feed(b"\x03" + b"\xff" * 30), [])


class TestF1SessionUid(unittest.TestCase):
    """Regresja: `m_sessionUID` ma 64 bity (naglowek, offset 7).

    Bledny odczyt `<I` przesuwa `m_sessionTime` o 4 bajty i daje smieciowy
    czas sesji - z tego powstawaly falszywe sesje (u Shina ok. 5000).
    """

    def test_uid_is_64_bit_and_time_is_aligned(self):
        adapter = F1UdpAdapter()
        uid = 0x0123456789ABCDEF
        packet = bytearray(f1_telemetry_packet())
        struct.pack_into("<Q", packet, 7, uid)
        struct.pack_into("<f", packet, 15, 12.5)
        frames = adapter.feed(bytes(packet))
        self.assertEqual(adapter.session_uid, uid)
        self.assertEqual(adapter.session_ids, {uid})
        self.assertEqual(len(frames), 1)
        # Czytanie 32-bit daloby tu 0x01234567 jako float albo inny smiec.
        self.assertAlmostEqual(frames[0].session_time, 12.5, places=3)
        self.assertEqual(adapter.dropped, 0)

    def test_uids_with_same_low_bits_are_two_sessions(self):
        adapter = F1UdpAdapter()
        low = 0x00000000CAFEBABE
        high = 0xFFFFFFFFCAFEBABE
        for uid in (low, high):
            packet = bytearray(f1_telemetry_packet())
            struct.pack_into("<Q", packet, 7, uid)
            adapter.feed(bytes(packet))
        self.assertEqual(adapter.session_uid, high)
        self.assertEqual(len(adapter.session_ids), 2)

    def test_player_index_other_than_zero_still_reads_lap(self):
        # Stary kolektor wymagal `pc == 0`. My bierzemy indeks z naglowka.
        adapter = F1UdpAdapter()
        adapter.feed(f1_lap_packet(player=7, current_ms=43100, last_ms=85000))
        frames = adapter.feed(f1_telemetry_packet(player=7, speed=321))
        self.assertEqual(len(frames), 1)
        self.assertEqual(frames[0].car_index, 7)
        self.assertEqual(frames[0].current_lap_ms, 43100)
        self.assertEqual(frames[0].last_lap_ms, 85000)
        self.assertAlmostEqual(frames[0].speed_kmh, 321.0)


class TestRecorder(unittest.TestCase):
    def test_writes_csv_and_jsonl(self):
        with tempfile.TemporaryDirectory() as tmp:
            frame = TelemetryFrame(game="f1_24", received_at=1.5, source="10.0.0.2",
                                   speed_kmh=280.5, gear=7, tyre_temp_c=(90.0, 91.0, 88.0, 89.0))
            with Recorder(out_dir=tmp, game="f1_24", echo=False) as rec:
                rec.write(frame)
                csv_path, jsonl_path = rec.csv_path, rec.jsonl_path

            lines = csv_path.read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(lines), 2)
            header = lines[0].split(",")
            self.assertIn("speed_kmh", header)
            row = dict(zip(header, lines[1].split(",")))
            self.assertEqual(row["speed_kmh"], "280.5")
            self.assertEqual(row["tyre_temp_c"], "90;91;88;89")
            self.assertEqual(row["rpm"], "")

            data = json.loads(jsonl_path.read_text(encoding="utf-8").strip())
            self.assertEqual(data["gear"], 7)
            self.assertEqual(data["tyre_temp_c"], [90.0, 91.0, 88.0, 89.0])
            self.assertIsNone(data["rpm"])


class TestReceiverWiring(unittest.TestCase):
    def test_default_ports(self):
        from telemetry.receiver import build_parser
        parser = build_parser()
        args = parser.parse_args(["--game", "f1"])
        self.assertEqual(args.port, None)
        args = parser.parse_args(["--game", "acc", "--host", "192.168.1.50"])
        self.assertEqual(args.host, "192.168.1.50")


if __name__ == "__main__":
    unittest.main()
