"""Dane Shina z Monzy (F1 24, PS4, wyscig 53 okrazen) jako fixture parsera.

Zrodlo liczb: `eksport_F1_kompletny.md` (sekcja 7) i `eksport_rozmow_F1.md`
(sesja "Telemetria wyscigu na Monzy"). To opis w prozie, nie surowy strumien
UDP, dlatego:

- odtwarzamy dokladnie to, co jest podane jako liczba: najlepsze okrazenie
  #41 = 1:25,000 (85 000 ms), sektory 22,9 / 43,1 / 19,0 s, paliwo start
  94,9 L i koniec 2,8 L, V-max 343 km/h i 321 km/h na #41, ERS 1372 kJ na #41,
  opony Inter na starcie i C3 od okrazenia 35, wiek opony 5 na #41.
- NIE odtwarzamy tego, czego w opisie nie ma jako probki: 20 Hz strumienia
  predkosci po calej petic, 40% pelnego gazu, zuzycia opon 6%, cisnien
  25,5/28,5 PSI, stref DRS i lini sektorow w metrach.

Czyli: ten plik sprawdza parser na pewnych liczbach z jego sesji, a nie
odtwarza jego pliku JSONL (ten jest na offline'owym Samsungu).
"""

from __future__ import annotations

import struct
import unittest

from telemetry.f1_24 import F1UdpAdapter
from telemetry.race_analysis import format_ms
from tests.test_adapters import (f1_lap_packet, f1_session_packet,
                                 f1_status_packet, f1_telemetry_packet)

BEST_LAP_MS = 85000          # 1:25,000
S1_MS = 22900                # 22,9 s
S2_MS = 43100                # 43,1 s
S3_MS = 19000                # 19,0 s
ERS_BEST_LAP_J = 1372000     # 1372 kJ


class TestMonzaBestLap(unittest.TestCase):
    """Okrazenie #41: 1:25,000 i sektory 22,9 / 43,1 / 19,0 s."""

    def _frame(self, speed=321):
        adapter = F1UdpAdapter()
        adapter.feed(f1_session_packet(air=25, track=32, lap_length=5793,
                                       sector2_start=1845.0,
                                       sector3_start=3460.0))
        adapter.feed(f1_lap_packet(current_ms=BEST_LAP_MS, last_ms=BEST_LAP_MS,
                                   s1_ms=S1_MS, s2_ms=S2_MS,
                                   position=1, lap=41, sector=2,
                                   distance=5720.0))
        adapter.feed(f1_status_packet(fuel=2.8, fuel_laps=1.6, compound=18,
                                      age=5, ers_j=250000.0,
                                      ers_lap_j=ERS_BEST_LAP_J))
        frames = adapter.feed(f1_telemetry_packet(speed=speed))
        self.assertEqual(len(frames), 1)
        return frames[0]

    def test_lap_time_and_sectors(self):
        f = self._frame()
        self.assertEqual(f.lap_number, 41)
        self.assertEqual(f.last_lap_ms, BEST_LAP_MS)
        self.assertEqual(f.best_lap_ms, BEST_LAP_MS)
        self.assertEqual(f.sector1_ms, S1_MS)
        self.assertEqual(f.sector2_ms, S2_MS)
        # sektor 3 nie ma pola w pakiecie: czas okrazenia - s1 - s2
        self.assertEqual(f.sector3_ms, S3_MS)
        self.assertEqual(f.sector1_ms + f.sector2_ms + f.sector3_ms,
                         BEST_LAP_MS)
        self.assertEqual(format_ms(BEST_LAP_MS), "1:25.000")

    def test_speed_tyres_fuel_ers(self):
        f = self._frame()
        self.assertAlmostEqual(f.speed_kmh, 321.0)     # V-max na #41
        self.assertEqual(f.tyre_compound, "C3")        # 18 = C3
        self.assertEqual(f.tyre_age_laps, 5)           # wiek 5 okrazen
        self.assertAlmostEqual(f.fuel_l, 2.8, places=3)
        self.assertAlmostEqual(f.ers_deployed_lap_j, ERS_BEST_LAP_J, places=0)

    def test_session_temps_from_packet(self):
        f = self._frame()
        self.assertEqual(f.track_temp_c, 32.0)
        self.assertEqual(f.air_temp_c, 25.0)


class TestMonzaRaceStart(unittest.TestCase):
    """Start wyscigu: 94,9 L, nowe Inter, wiek 0, V-max sesji 343 km/h."""

    def test_start_fuel_and_inter(self):
        adapter = F1UdpAdapter()
        adapter.feed(f1_status_packet(fuel=94.9, fuel_laps=54.0, compound=7,
                                      age=0, ers_j=4000000.0, ers_lap_j=0.0))
        frames = adapter.feed(f1_telemetry_packet(speed=343))
        self.assertEqual(len(frames), 1)
        f = frames[0]
        self.assertAlmostEqual(f.fuel_l, 94.9, places=3)
        self.assertEqual(f.tyre_compound, "Inter")     # 7 = Inter
        self.assertEqual(f.tyre_age_laps, 0)
        self.assertAlmostEqual(f.speed_kmh, 343.0)     # V-max sesji
        self.assertAlmostEqual(f.ers_store_j, 4000000.0, places=0)
        self.assertAlmostEqual(f.ers_deployed_lap_j, 0.0)

    def test_fuel_use_matches_53_laps(self):
        # 94,9 -> 2,8 L na 53 okrazenia = 1,738 L/okr.
        per_lap = (94.9 - 2.8) / 53
        self.assertAlmostEqual(per_lap, 1.738, places=3)

    def test_monza_lap_length(self):
        adapter = F1UdpAdapter()
        adapter.feed(f1_session_packet(air=25, track=32, lap_length=5793,
                                       sector2_start=1845.0,
                                       sector3_start=3460.0))
        layout = adapter.layout("monza")
        self.assertIsNotNone(layout)
        self.assertEqual(layout.lap_length_m, 5793.0)
        self.assertEqual([g.sector for g in layout.gates], [1, 2, 3])


class TestStrictHeaderSizes(unittest.TestCase):
    def test_header_uid_offset_matches_spec(self):
        # m_sessionUID na offsecie 7 (u64), m_sessionTime na 15 (f32).
        from tests.test_adapters import f1_header
        header = f1_header(6)
        self.assertEqual(len(header), 29)
        self.assertEqual(struct.unpack_from("<Q", header, 7)[0],
                         0x0123456789ABCDEF)
        self.assertAlmostEqual(struct.unpack_from("<f", header, 15)[0], 12.5,
                               places=4)


if __name__ == "__main__":
    unittest.main()
