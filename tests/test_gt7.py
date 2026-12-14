"""Testy adaptera GT7: budujemy pakiet tak jak gra (Salsa20), potem czytamy.

Gra wysyla datagram, w ktorym bajty 0x40-0x43 sa JAWNE (to jest ziarno nonce).
Dlatego pomocnik `encrypt_gt7` szyfruje caly pakiet, a potem wpisuje ziarno
z powrotem w te 4 bajty — dokladnie tak, jak to widac na drucie.
"""

from __future__ import annotations

import math
import struct
import unittest

from telemetry.gt7 import KEY, MAGIC, GT7Adapter, decrypt, fix_packet_end
from telemetry.salsa20 import keystream, xor
from telemetry.sectors import TRACKS

IV1 = 0x12345678
XOR_A = 0xDEADBEAF
XOR_B = 0xDEADBEEF


def gt7_packet(size=296, packet_id=1000, speed_mps=69.44, rpm=7250.0,
               gear_raw=4, throttle_raw=200, brake_raw=30, fuel=42.5,
               capacity=100.0, best=90432, last=91200, lap=3, position=2,
               tyre=(85.5, 86.0, 88.0, 89.0), pos=(120.5, -3.25, 480.0),
               car_id=1234, end_byte=0x80) -> bytes:
    buf = bytearray(size)
    struct.pack_into("<I", buf, 0x00, MAGIC)
    struct.pack_into("<f", buf, 0x04, pos[0])
    struct.pack_into("<f", buf, 0x08, pos[1])
    struct.pack_into("<f", buf, 0x0C, pos[2])
    struct.pack_into("<f", buf, 0x3C, rpm)
    struct.pack_into("<f", buf, 0x44, fuel)
    struct.pack_into("<f", buf, 0x48, capacity)
    struct.pack_into("<f", buf, 0x4C, speed_mps)
    for offset, temp in zip((0x60, 0x64, 0x68, 0x6C), tyre):
        struct.pack_into("<f", buf, offset, temp)
    struct.pack_into("<i", buf, 0x70, packet_id)
    struct.pack_into("<h", buf, 0x74, lap)
    struct.pack_into("<h", buf, 0x76, 10)
    struct.pack_into("<i", buf, 0x78, best)
    struct.pack_into("<i", buf, 0x7C, last)
    struct.pack_into("<h", buf, 0x84, position)
    buf[0x8E] = 0b00000011        # na torze, bez pauzy
    buf[0x90] = gear_raw          # bieg + sugerowany bieg (0)
    buf[0x91] = throttle_raw
    buf[0x92] = brake_raw
    struct.pack_into("<i", buf, 0x124, car_id)
    buf[-1] = end_byte
    return bytes(buf)


def encrypt_gt7(plain: bytes, iv1: int = IV1, xor_const: int = XOR_A) -> bytes:
    nonce = (iv1 ^ xor_const).to_bytes(4, "little") + iv1.to_bytes(4, "little")
    cipher = bytearray(xor(plain, KEY, nonce))
    cipher[0x40:0x44] = iv1.to_bytes(4, "little")
    return bytes(cipher)


class TestSalsa20(unittest.TestCase):
    def test_reference_vector(self):
        """Wektor z opisu Salsa20: klucz 0x80 + 31 zer, nonce 8 zer."""
        key = bytes([0x80]) + bytes(31)
        expected = bytes.fromhex(
            "E3BE8FDD8BECA2E3EA8EF9475B29A6E7003951E1097A5C38D23B7A5FAD9F6844"
            "B22C97559E2723C7CBBD3FE4FC8D9A0744652A83E72A9C461876AF4D7EF1A117")
        self.assertEqual(keystream(key, bytes(8), 64), expected)

    def test_xor_is_symmetric(self):
        data = b"Sim Racing AI Team" * 3
        nonce = bytes.fromhex("1122334455667788")
        key = KEY
        self.assertEqual(xor(xor(data, key, nonce), key, nonce), data)


class TestDecrypt(unittest.TestCase):
    def test_packet_a_roundtrip(self):
        plain = gt7_packet()
        cipher = encrypt_gt7(plain)
        self.assertEqual(len(cipher), 296)
        out = decrypt(cipher)
        self.assertIsNotNone(out)
        self.assertEqual(struct.unpack_from("<I", out, 0)[0], MAGIC)
        # pola poza ziarnem nonce musza wrocic bez zmian
        self.assertAlmostEqual(struct.unpack_from("<f", out, 0x4C)[0], 69.44, places=4)

    def test_packet_b_uses_other_constant(self):
        cipher = encrypt_gt7(gt7_packet(size=316), xor_const=XOR_B)
        self.assertIsNotNone(decrypt(cipher, XOR_B))
        # bez podania stalej adapter sam ja znajdzie po rozmiarze
        self.assertIsNotNone(decrypt(cipher))

    def test_bad_magic_is_rejected(self):
        plain = bytearray(gt7_packet())
        struct.pack_into("<I", plain, 0, 0xDEADBEEF)
        self.assertIsNone(decrypt(encrypt_gt7(bytes(plain))))

    def test_short_datagram_is_rejected(self):
        self.assertIsNone(decrypt(b"\x00" * 40))


class TestFixPacketEnd(unittest.TestCase):
    def test_small_end_byte_is_replaced(self):
        fixed, changed = fix_packet_end(b"abc\x03")
        self.assertTrue(changed)
        self.assertEqual(fixed, b"abc\x80")

    def test_good_end_byte_is_untouched(self):
        fixed, changed = fix_packet_end(b"abc\x80")
        self.assertFalse(changed)
        self.assertEqual(fixed, b"abc\x80")


class TestGT7Adapter(unittest.TestCase):
    def test_packet_a_values(self):
        adapter = GT7Adapter()
        frames = adapter.feed(encrypt_gt7(gt7_packet()), source="192.168.1.30")
        self.assertEqual(len(frames), 1)
        f = frames[0]
        self.assertEqual(f.game, "gt7")
        self.assertEqual(f.source, "192.168.1.30")
        self.assertAlmostEqual(f.speed_kmh, 69.44 * 3.6, places=2)
        self.assertEqual(f.rpm, 7250)
        self.assertEqual(f.gear, 4)
        self.assertAlmostEqual(f.throttle, 200 / 255, places=5)
        self.assertAlmostEqual(f.brake, 30 / 255, places=5)
        self.assertAlmostEqual(f.fuel_l, 42.5, places=4)
        self.assertEqual(f.best_lap_ms, 90432)
        self.assertEqual(f.last_lap_ms, 91200)
        self.assertEqual(f.lap_number, 3)
        self.assertEqual(f.position, 2)
        self.assertEqual(f.tyre_temp_c, (85.5, 86.0, 88.0, 89.0))
        self.assertAlmostEqual(f.pos_x, 120.5, places=3)
        self.assertAlmostEqual(f.pos_y, -3.25, places=3)
        self.assertAlmostEqual(f.pos_z, 480.0, places=3)
        self.assertEqual(adapter.packet_format, "A")
        # GT7 nie wysyla tych danych - musza zostac puste
        self.assertIsNone(f.tyre_compound)
        self.assertIsNone(f.tyre_age_laps)
        self.assertIsNone(f.current_lap_ms)
        self.assertIsNone(f.air_temp_c)
        self.assertIsNone(f.sector1_ms)

    def test_packet_b_values(self):
        adapter = GT7Adapter()
        frames = adapter.feed(encrypt_gt7(gt7_packet(size=316, speed_mps=55.0),
                                          xor_const=XOR_B))
        self.assertEqual(len(frames), 1)
        self.assertAlmostEqual(frames[0].speed_kmh, 55.0 * 3.6, places=2)
        self.assertEqual(adapter.packet_format, "B")

    def test_gear_mapping(self):
        frames = GT7Adapter().feed(encrypt_gt7(gt7_packet(gear_raw=0)))
        self.assertEqual(frames[0].gear, -1)          # 0 w grze = wsteczny
        frames = GT7Adapter().feed(encrypt_gt7(gt7_packet(gear_raw=15)))
        self.assertEqual(frames[0].gear, 0)           # 15 w grze = luz
        frames = GT7Adapter().feed(encrypt_gt7(gt7_packet(gear_raw=7)))
        self.assertEqual(frames[0].gear, 7)

    def test_unset_lap_times_are_none(self):
        frames = GT7Adapter().feed(encrypt_gt7(gt7_packet(best=-1, last=-1)))
        self.assertIsNone(frames[0].best_lap_ms)
        self.assertIsNone(frames[0].last_lap_ms)

    def test_end_byte_is_fixed(self):
        adapter = GT7Adapter()
        frames = adapter.feed(encrypt_gt7(gt7_packet(end_byte=0x03)))
        self.assertEqual(len(frames), 1)
        self.assertEqual(adapter.end_fixes, 1)
        # wartosci telemetrii nietkniete przez poprawke
        self.assertEqual(frames[0].rpm, 7250)

    def test_duplicate_packet_is_dropped(self):
        adapter = GT7Adapter()
        first = adapter.feed(encrypt_gt7(gt7_packet(packet_id=500)))
        second = adapter.feed(encrypt_gt7(gt7_packet(packet_id=500)))
        self.assertEqual(len(first), 1)
        self.assertEqual(second, [])
        self.assertEqual(adapter.dropped, 1)

    def test_session_restart_resets_counter(self):
        adapter = GT7Adapter()
        adapter.feed(encrypt_gt7(gt7_packet(packet_id=9000)))
        frames = adapter.feed(encrypt_gt7(gt7_packet(packet_id=10)))
        self.assertEqual(len(frames), 1)

    def test_garbage_is_counted(self):
        adapter = GT7Adapter()
        self.assertEqual(adapter.feed(b"\x00" * 30), [])
        self.assertEqual(adapter.feed(bytes(296)), [])
        self.assertEqual(adapter.decode_errors, 2)

    def test_sectors_from_positions(self):
        layout = TRACKS["test_circle"]
        adapter = GT7Adapter(layout)
        step_s = 2000.0 / 120.0 / 1000.0       # jedno okrazenie = 2 s, 120 próbek
        last = None
        for i in range(130):
            theta = -0.05 + (i / 120.0) * 2 * math.pi
            plain = gt7_packet(packet_id=100 + i,
                               pos=(500 * math.cos(theta), 0.0, 500 * math.sin(theta)))
            frames = adapter.feed(encrypt_gt7(plain), now=1000.0 + i * step_s)
            self.assertEqual(len(frames), 1)
            last = frames[0]
        self.assertIsNotNone(last.sector1_ms)
        self.assertAlmostEqual(last.sector1_ms, 2000.0 / 3, delta=5)
        self.assertAlmostEqual(last.sector2_ms, 2000.0 / 3, delta=5)
        self.assertAlmostEqual(last.sector3_ms, 2000.0 / 3, delta=5)
        self.assertEqual(last.sector, 1)       # po pelnym okrazeniu znowu sektor 1


if __name__ == "__main__":
    unittest.main()
