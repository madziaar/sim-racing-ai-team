"""Testy delty po odcinkach drogi (`telemetry/section_delta.py`).

Budujemy okrazenia syntetyczne: czas rosnie proporcjonalnie do dystansu,
plus lokalne zwolnienie w jednej strefie. Dzieki temu wiadomo, gdzie strata
ma sie pokazac i ile ma wyniesc.
"""

from __future__ import annotations

import unittest

from telemetry.model import TelemetryFrame
from telemetry.section_delta import (_lap_samples, _time_at, analyse,
                                     summary_line)

TRACK = 3000.0


def lap_frames(number: int, total_ms: float, zones=(), step: float = 50.0,
               rain: float | None = 0.0, sector_at=None) -> list[TelemetryFrame]:
    frames = []
    distance = 0.0
    while distance <= TRACK + 0.1:
        extra = sum(amount * min(max((distance - start) / (end - start), 0.0), 1.0)
                    for start, end, amount in zones)
        time_ms = total_ms * distance / TRACK + extra
        sector = sector_at(distance) if sector_at else (
            1 if distance < 1000 else 2 if distance < 2000 else 3)
        frames.append(TelemetryFrame(
            game="f1_24", received_at=0.0, lap_number=number,
            lap_distance_m=distance, current_lap_ms=int(round(time_ms)),
            sector=sector, rain_intensity=rain, speed_kmh=200.0))
        distance += step
    return frames


class TestInterpolation(unittest.TestCase):
    def test_linear_between_samples(self):
        samples = [(0.0, 0.0, 1), (1000.0, 100000.0, 2)]
        self.assertAlmostEqual(_time_at(samples, 0.0), 0.0)
        self.assertAlmostEqual(_time_at(samples, 500.0), 50000.0)
        self.assertAlmostEqual(_time_at(samples, 1000.0), 100000.0)

    def test_outside_range_returns_none(self):
        samples = [(100.0, 1000.0, 1), (200.0, 2000.0, 1)]
        self.assertIsNone(_time_at(samples, 50.0))
        self.assertIsNone(_time_at(samples, 250.0))

    def test_keeps_one_sample_per_distance(self):
        frames = lap_frames(1, 90000.0)
        frames.append(TelemetryFrame(game="f1_24", received_at=0.0,
                                     lap_number=1, lap_distance_m=500.0,
                                     current_lap_ms=15010))
        samples = _lap_samples(frames)[1]
        distances = [item[0] for item in samples]
        self.assertEqual(len(distances), len(set(distances)))


class TestAnalyse(unittest.TestCase):
    def test_identical_laps_have_no_loss(self):
        frames = lap_frames(1, 90000.0) + lap_frames(2, 90000.0)
        result = analyse(frames)
        self.assertTrue(result["available"])
        self.assertEqual(result["sections"], [])
        self.assertEqual(result["laps_compared"], 1)

    def test_local_slow_zone_is_found(self):
        reference = lap_frames(1, 90000.0)
        slow = lap_frames(2, 90300.0, zones=((1000.0, 1100.0, 300.0),))
        result = analyse(reference + slow)
        self.assertTrue(result["available"])
        self.assertEqual(result["reference_lap"], 1)
        worst = result["sections"][0]
        self.assertEqual(worst["lap_number"], 2)
        self.assertAlmostEqual(worst["start_m"], 1000.0, delta=50.0)
        self.assertGreater(worst["loss_ms"], 100.0)
        self.assertIn("1000", summary_line(result))

    def test_sector_totals_add_up(self):
        reference = lap_frames(1, 90000.0)
        slow = lap_frames(2, 90400.0, zones=((1500.0, 1700.0, 400.0),))
        result = analyse(reference + slow)
        total = sum(item["loss_ms"] for item in result["sector_loss_ms"])

        # Suma strat po sektorach musi byc suma strat po odcinkach, czyli
        # roznica czasu calego okrazenia wzgledem odniesienia.
        lap_delta = ((slow[-1].current_lap_ms - slow[0].current_lap_ms)
                     - (reference[-1].current_lap_ms - reference[0].current_lap_ms))
        self.assertAlmostEqual(total, lap_delta, delta=200.0)
        self.assertGreater(total, 0.0)

        sectors = {item["sector"]: item["loss_ms"] for item in result["sector_loss_ms"]}
        self.assertEqual([item["name"] for item in result["sector_loss_ms"]],
                         ["S1", "S2", "S3"])
        # najwieksza strata jest w sektorze 2 (tam jest strefa zwolnienia)
        self.assertEqual(max(sectors, key=sectors.get), 2)

    def test_too_few_samples_gives_note(self):
        frames = lap_frames(1, 90000.0, step=600.0) + lap_frames(2, 90000.0, step=600.0)
        result = analyse(frames)
        self.assertFalse(result["available"])
        self.assertIn("probek dystansu", result["note"])
        self.assertIn("20", result["note"])

    def test_single_lap_gives_note(self):
        result = analyse(lap_frames(1, 90000.0))
        self.assertFalse(result["available"])
        self.assertIn("2", result["note"])

    def test_no_distance_column_gives_note(self):
        frames = [TelemetryFrame(game="f1_24", received_at=0.0, lap_number=1,
                                 current_lap_ms=1000, speed_kmh=200.0),
                  TelemetryFrame(game="f1_24", received_at=0.0, lap_number=2,
                                 current_lap_ms=1000, speed_kmh=200.0)]
        result = analyse(frames)
        self.assertFalse(result["available"])
        self.assertIn("dystansem", result["note"])

    def test_only_same_condition_is_compared(self):
        frames = (lap_frames(1, 90000.0, rain=0.0)
                  + lap_frames(2, 90500.0, rain=0.0)
                  + lap_frames(3, 98000.0, rain=0.5))
        result = analyse(frames)
        self.assertTrue(result["available"])
        self.assertEqual(result["condition"], "sucho")
        self.assertEqual(result["skipped_other_condition"], 1)
        self.assertEqual({item["lap_number"] for item in result["sections"]}, {2})

    def test_excluded_laps_are_skipped(self):
        frames = (lap_frames(1, 90000.0) + lap_frames(2, 93000.0)
                  + lap_frames(3, 90100.0))
        result = analyse(frames, exclude={2})
        self.assertTrue(result["available"])
        self.assertEqual(result["laps_compared"], 1)
        self.assertEqual({item["lap_number"] for item in result["sections"]}, {3})


if __name__ == "__main__":
    unittest.main()
