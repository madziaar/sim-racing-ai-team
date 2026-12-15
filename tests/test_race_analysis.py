"""Testy analizy wyscigu (`telemetry/race_analysis.py`).

Fixture `tests/fixtures/monza_53_laps.csv` to wyscig Shina z Monzy: 53 okrazenia,
zjazdy po 26 i 34, paliwo 94,9 -> 2,8 L, najlepsze #41 = 1:25,000, srednia
czystych 1:35,660. Plik ma format CSV z `Recorder`, wiec przechodzi ta sama
droga co dane z gry.
"""

from __future__ import annotations

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from telemetry.model import Recorder, TelemetryFrame
from telemetry.race_analysis import (analyse, build_laps, format_ms,
                                     frame_from_row, main, read_frames,
                                     split_stints)

FIXTURE = Path(__file__).parent / "fixtures" / "monza_53_laps.csv"


def monza_report():
    return analyse(read_frames(FIXTURE))


def frame(lap_number, current=0, last=None, compound="C3", age=0, fuel=None,
          speed=300.0, s1=None, s2=None, ers=None):
    return TelemetryFrame(game="f1_24", received_at=0.0, speed_kmh=speed,
                          lap_number=lap_number, current_lap_ms=current,
                          last_lap_ms=last, tyre_compound=compound,
                          tyre_age_laps=age, fuel_l=fuel, sector1_ms=s1,
                          sector2_ms=s2, ers_deployed_lap_j=ers)


class TestMonzaFixture(unittest.TestCase):
    def test_laps_and_pit_stops(self):
        report = monza_report()
        # 54 grupy: 53 okrazenia wyscigu + ogon (54. okrazenie bez czasu).
        self.assertEqual(len(report.laps), 54)
        self.assertEqual(sum(1 for l in report.laps if l.time_ms), 53)
        self.assertEqual(len(report.stints), 3)
        self.assertEqual([(s.first_lap, s.last_lap) for s in report.stints],
                         [(1, 26), (27, 34), (35, 53)])
        self.assertTrue(report.laps[25].pit_in)      # po okr. 26 zjazd
        self.assertTrue(report.laps[26].pit_out)     # okr. 27 wyjazd
        self.assertTrue(report.laps[33].pit_in)      # po okr. 34 zjazd
        self.assertTrue(report.laps[34].pit_out)     # okr. 35 wyjazd
        self.assertEqual([s.compound for s in report.stints],
                         ["Inter", "Inter", "C3"])

    def test_best_and_average_lap(self):
        report = monza_report()
        self.assertEqual(report.best_lap_ms, 85000)      # 1:25,000
        self.assertEqual(report.best_lap_number, 41)
        self.assertAlmostEqual(report.avg_clean_ms, 95660.0, delta=1.0)  # 1:35,66
        self.assertEqual(sum(1 for lap in report.laps if lap.clean and lap.time_ms), 49)
        self.assertEqual(format_ms(report.best_lap_ms), "1:25.000")
        self.assertEqual(format_ms(report.avg_clean_ms), "1:35.660")

    def test_sectors_best_lap(self):
        report = monza_report()
        lap = next(l for l in report.laps if l.number == 41)
        self.assertEqual(lap.sector1_ms, 22900)   # 22,9 s
        self.assertEqual(lap.sector2_ms, 43100)   # 43,1 s
        self.assertEqual(lap.sector3_ms, 19000)   # 19,0 s
        self.assertEqual(report.ideal_lap_ms, 85000)

    def test_fuel(self):
        report = monza_report()
        self.assertAlmostEqual(report.fuel_start_l, 94.9, delta=0.05)
        self.assertAlmostEqual(report.fuel_end_l, 2.8, delta=0.05)
        self.assertAlmostEqual(report.fuel_per_lap_l, 1.738, delta=0.02)
        self.assertAlmostEqual(report.fuel_laps_left, 1.6, delta=0.2)

    def test_vmax_and_ers(self):
        report = monza_report()
        self.assertAlmostEqual(report.vmax_kmh, 343.0)
        self.assertEqual(report.vmax_lap_number, 12)
        self.assertAlmostEqual(report.best_lap_vmax_kmh, 321.0)
        self.assertAlmostEqual(report.ers_best_lap_kj, 1372.0, delta=0.5)
        self.assertGreater(report.ers_total_kj, 50000.0)

    def test_degradation_on_soft_stint(self):
        report = monza_report()
        soft = report.stints[-1]
        self.assertGreater(soft.degradation_ms_per_lap, 200.0)
        self.assertLess(soft.degradation_ms_per_lap, 600.0)
        # na suchym opona traci wiecej niz na deszczowej (stint 1)
        self.assertGreater(soft.degradation_ms_per_lap,
                           report.stints[0].degradation_ms_per_lap)
        self.assertIsNotNone(soft.fuel_per_lap_l)
        self.assertAlmostEqual(soft.fuel_per_lap_l, 1.738, delta=0.03)


class TestOutput(unittest.TestCase):
    def test_text_report(self):
        text = monza_report().to_text()
        self.assertIn("Analiza wyscigu: f1_24, 53 okrazen", text)
        self.assertIn("#41 1:25.000", text)
        self.assertIn("1:35.660", text)
        self.assertIn("343 km/h", text)
        self.assertIn("1.74 L/okr.", text)
        self.assertIn("Stinty:", text)

    def test_json_report(self):
        report = monza_report()
        data = json.loads(json.dumps(report.to_dict()))
        self.assertEqual(data["lap_count"], 54)
        self.assertEqual(data["completed_laps"], 53)
        self.assertEqual(data["clean_laps"], 49)
        self.assertEqual(data["best_lap"], {"number": 41, "time_ms": 85000})
        self.assertEqual(len(data["stints"]), 3)
        self.assertEqual(len(data["laps"]), 54)
        self.assertAlmostEqual(data["fuel"]["per_lap_l"], 1.738, delta=0.02)

    def test_cli_writes_json(self):
        with tempfile.TemporaryDirectory() as tmp, \
                contextlib.redirect_stdout(io.StringIO()) as out_text, \
                contextlib.redirect_stderr(io.StringIO()):
            out = Path(tmp) / "raport.json"
            code = main([str(FIXTURE), "--json", str(out)])
            self.assertEqual(code, 0)
            data = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(data["best_lap"]["time_ms"], 85000)
            self.assertIn("#41 1:25.000", out_text.getvalue())
            self.assertEqual(main([str(Path(tmp) / "brak.csv")]), 2)

    def test_csv_and_jsonl_give_same_report(self):
        frames = [
            frame(1, current=90000, last=None, compound="C3", age=0, fuel=50.0),
            frame(1, current=90000, last=None, compound="C3", age=0, fuel=48.0),
            frame(2, current=91500, last=90000, compound="C3", age=1,
                  fuel=48.0),
            frame(2, current=91500, last=90000, compound="C3", age=1,
                  fuel=46.0),
            frame(3, current=93000, last=91500, compound="C3", age=2,
                  fuel=46.0),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            with Recorder(out_dir=tmp, game="f1_24", echo=False) as rec:
                for item in frames:
                    rec.write(item)
                csv_path, jsonl_path = rec.csv_path, rec.jsonl_path
            from_csv = analyse(read_frames(csv_path)).to_dict()
            from_jsonl = analyse(read_frames(jsonl_path)).to_dict()
        self.assertEqual(from_csv["best_lap"], from_jsonl["best_lap"])
        self.assertAlmostEqual(from_csv["avg_clean_ms"],
                               from_jsonl["avg_clean_ms"], places=3)
        self.assertEqual(len(from_csv["laps"]), len(from_jsonl["laps"]))


class TestLapBuilding(unittest.TestCase):
    def test_pit_detected_by_compound_change_only(self):
        frames = [
            frame(1, current=90000, last=None, compound="C3", age=0),
            frame(2, current=90000, last=90000, compound="C3", age=1),
            frame(3, current=91000, last=90000, compound="C4", age=0),
            frame(4, current=90000, last=91000, compound="C4", age=1),
        ]
        laps = build_laps(frames)
        self.assertTrue(laps[1].pit_in)
        self.assertTrue(laps[2].pit_out)
        self.assertEqual(len(split_stints(laps)), 2)

    def test_pit_detected_by_refuel(self):
        frames = [
            frame(1, current=90000, last=None, compound="C3", age=0, fuel=30.0),
            frame(2, current=90000, last=90000, compound="C3", age=1, fuel=30.0),
            frame(3, current=90000, last=90000, compound="C3", age=2, fuel=60.0),
        ]
        laps = build_laps(frames)
        self.assertTrue(laps[1].pit_in)
        self.assertTrue(laps[2].pit_out)

    def test_unclosed_last_lap_has_no_time(self):
        frames = [
            frame(1, current=90000, last=None),
            frame(2, current=40000, last=90000),
        ]
        report = analyse(frames)
        self.assertEqual(report.laps[0].time_ms, 90000)
        self.assertIsNone(report.laps[1].time_ms)
        self.assertTrue(any("bez czasu" in note for note in report.notes))

    def test_row_without_optional_columns(self):
        f = frame_from_row({"game": "f1_24", "lap_number": "7",
                            "speed_kmh": "281.5", "tyre_temp_c": "90;91;88;89",
                            "fuel_l": ""})
        self.assertEqual(f.lap_number, 7)
        self.assertAlmostEqual(f.speed_kmh, 281.5)
        self.assertEqual(f.tyre_temp_c, (90.0, 91.0, 88.0, 89.0))
        self.assertIsNone(f.fuel_l)
        self.assertIsNone(f.rpm)


if __name__ == "__main__":
    unittest.main()
