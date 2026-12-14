"""Testy liczenia sektorów.

Dwa przypadki:
1. linie jako dystans w metrach (tak podaje F1 24 w pakiecie Session),
2. linie jako odcinki w swiecie gry (tak trzeba zrobic dla GT7).

Przypadek F1 24 jest testem krzyzowym: porównujemy wynik liczenia z czasami,
ktore gra wysyla w pakiecie Lap Data. Jesli sie zgadzaja, logika jest dobra.
"""

from __future__ import annotations

import math
import unittest

from telemetry.f1_24 import F1UdpAdapter
from telemetry.sectors import (GateDistance, GateLine2D, SectorTracker,
                               TrackLayout, circle_layout,
                               layout_from_sector_starts)
from tests.test_adapters import (f1_lap_packet, f1_session_packet,
                                 f1_telemetry_packet)


class TestTrackLayout(unittest.TestCase):
    def test_sorts_gates_by_sector(self):
        layout = TrackLayout("x", gates=(GateDistance(3, 400.0),
                                         GateDistance(1, 0.0),
                                         GateDistance(2, 200.0)))
        self.assertEqual([g.sector for g in layout.gates], [1, 2, 3])

    def test_rejects_mixed_gate_types(self):
        with self.assertRaises(TypeError):
            TrackLayout("x", gates=(GateDistance(1, 0.0),
                                    GateLine2D(2, 0, 0, 1, 1)))

    def test_rejects_unknown_mode(self):
        with self.assertRaises(ValueError):
            TrackLayout("x", mode="gps")


class TestDistanceSectors(unittest.TestCase):
    """Sektory z dystansu, sprawdzone na danych z pakietu F1 24."""

    def _drive_one_lap(self, tracker, lap_length, lap_ms, step_m=300.0):
        ms_per_m = lap_ms / lap_length
        distance = 0.0
        while distance <= lap_length:
            tracker.update(distance * ms_per_m, distance_m=distance)
            distance += step_m
        # domkniecie: powrót przez linie startu (dystans spada)
        tracker.update(lap_length * ms_per_m + step_m * ms_per_m, distance_m=step_m)

    def test_matches_packet_sector_times(self):
        # Tor 6000 m, sektory 1900 / 3900 / 6000 m, okrazenie 90 000 ms.
        # Z tego wychodzi: sektor 1 = 28 500 ms, sektor 2 = 30 000 ms,
        # sektor 3 = 31 500 ms - i dokladnie to wpisujemy do pakietu Lap Data.
        adapter = F1UdpAdapter()
        adapter.feed(f1_session_packet(lap_length=6000, sector2_start=1900.0,
                                       sector3_start=3900.0))
        layout = adapter.layout()
        self.assertIsNotNone(layout)
        self.assertEqual(layout.lap_length_m, 6000.0)

        tracker = SectorTracker(layout)
        self._drive_one_lap(tracker, lap_length=6000.0, lap_ms=90000.0)

        self.assertEqual(tracker.laps_completed, 1)
        self.assertAlmostEqual(tracker.sector_time(1), 28500.0, delta=1.0)
        self.assertAlmostEqual(tracker.sector_time(2), 30000.0, delta=1.0)
        self.assertAlmostEqual(tracker.sector_time(3), 31500.0, delta=1.0)

        # To samo, co gra wysyla w pakiecie.
        adapter.feed(f1_lap_packet(last_ms=90000, current_ms=90000,
                                   s1_ms=28500, s2_ms=30000))
        frames = adapter.feed(f1_telemetry_packet())
        self.assertEqual(len(frames), 1)
        packet_s1 = frames[0].sector1_ms
        packet_s2 = frames[0].sector2_ms
        self.assertEqual(packet_s1, 28500)
        self.assertEqual(packet_s2, 30000)
        self.assertAlmostEqual(tracker.sector_time(1), packet_s1, delta=1.0)
        self.assertAlmostEqual(tracker.sector_time(2), packet_s2, delta=1.0)
        # sektor 3 z pakietu: czas okrazenia minus s1 i s2
        self.assertEqual(frames[0].sector3_ms, 90000 - 28500 - 30000)
        self.assertAlmostEqual(tracker.sector_time(3),
                               frames[0].sector3_ms, delta=1.0)

    def test_starting_mid_lap_sets_right_sector(self):
        layout = layout_from_sector_starts("t", 6000.0, 2000.0, 4000.0)
        tracker = SectorTracker(layout)
        tracker.update(0.0, distance_m=4500.0)
        self.assertEqual(tracker.sector, 3)

    def test_lap_completion_event(self):
        layout = layout_from_sector_starts("t", 1000.0, 300.0, 700.0)
        tracker = SectorTracker(layout)
        events = []
        for distance, t_ms in ((0, 0), (400, 40000), (800, 80000), (100, 100000)):
            events.extend(tracker.update(t_ms, distance_m=float(distance)))
        self.assertEqual([e.sector for e in events], [1, 2, 3])
        self.assertTrue(events[-1].lap_completed)
        self.assertEqual(tracker.lap, 1)


class TestLineSectors(unittest.TestCase):
    """Sektory z linii 2D — tak trzeba zrobic dla GT7."""

    def test_circle_three_equal_sectors(self):
        layout = circle_layout("circle", radius_m=500.0)
        tracker = SectorTracker(layout)
        lap_ms = 2000.0
        per_sample = lap_ms / 120.0
        for i in range(123):
            theta = -0.05 + (i / 120.0) * 2 * math.pi
            tracker.update(i * per_sample,
                           x=500 * math.cos(theta), z=500 * math.sin(theta))
        for sector in (1, 2, 3):
            self.assertAlmostEqual(tracker.sector_time(sector), lap_ms / 3, delta=3.0)
        self.assertEqual(tracker.laps_completed, 1)
        self.assertEqual(tracker.sector, 1)   # po 363 stopniach znowu sektor 1

    def test_crossing_detected_only_between_samples(self):
        layout = TrackLayout("line", mode="line",
                             gates=(GateLine2D(1, 0.0, -10.0, 0.0, 10.0),
                                    GateLine2D(2, 100.0, -10.0, 100.0, 10.0)))
        tracker = SectorTracker(layout)
        tracker.update(0.0, x=5.0, z=0.0)
        events = tracker.update(1000.0, x=105.0, z=0.0)
        # zdarzenie opisuje sektor, ktory sie WLASNIE skonczyl
        self.assertEqual([e.sector for e in events], [1])
        self.assertEqual(tracker.sector, 2)
        # linia x=100 lezy na 95% drogi z x=5 do x=105
        self.assertAlmostEqual(events[0].time_ms, 950.0, delta=1.0)
        self.assertAlmostEqual(events[0].duration_ms, 950.0, delta=1.0)

    def test_parallel_move_does_not_cross(self):
        layout = TrackLayout("line", mode="line",
                             gates=(GateLine2D(1, 0.0, -10.0, 0.0, 10.0),))
        tracker = SectorTracker(layout)
        tracker.update(0.0, x=5.0, z=0.0)
        events = tracker.update(1000.0, x=5.0, z=50.0)
        self.assertEqual(events, [])


if __name__ == "__main__":
    unittest.main()
