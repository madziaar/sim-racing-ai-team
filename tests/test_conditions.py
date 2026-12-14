"""Testy podzialu na pogode i regresji z paliwem.

Fixture `monza_mixed.csv`: 22 okrazenia, sucho na 1-17, deszcz od 18.
Stint 1 to okrazenia 1-10, stint 2 to 11-22, wiec stint 2 miesza warunki.
Plik ma 20 probek na okrazenie, wiec dziala tez analiza odcinkow.
"""

from __future__ import annotations

import json
import unittest
from pathlib import Path

from telemetry import roles
from telemetry.f1_24 import F1UdpAdapter
from telemetry.race_analysis import (MIN_FIT_LAPS, analyse, condition_of,
                                     fit_pace, read_frames)
from tests.test_adapters import f1_session_packet, f1_telemetry_packet

MIXED = Path(__file__).parent / "fixtures" / "monza_mixed.csv"
MONZA = Path(__file__).parent / "fixtures" / "monza_53_laps.csv"


def mixed_report():
    return analyse(read_frames(MIXED))


def mixed_analysis() -> dict:
    return mixed_report().to_dict(include_roles=False)


class TestWeatherSplit(unittest.TestCase):
    def test_stints_and_segments(self):
        data = mixed_analysis()
        self.assertEqual(len(data["stints"]), 2)
        first, second = data["stints"]
        self.assertEqual({s["condition"] for s in first["segments"]}, {"sucho"})
        self.assertEqual({s["condition"] for s in second["segments"]},
                         {"sucho", "deszcz"})
        # stint 2: sucho 11-17, deszcz 18-22
        dry, wet = second["segments"]
        self.assertEqual((dry["first_lap"], dry["last_lap"]), (11, 17))
        self.assertEqual((wet["first_lap"], wet["last_lap"]), (18, 22))

    def test_conditions_have_separate_pace(self):
        data = mixed_analysis()
        conditions = data["conditions"]
        self.assertIn("dry", conditions)
        self.assertIn("wet", conditions)
        self.assertEqual(conditions["dry"]["laps"], 15)
        self.assertEqual(conditions["wet"]["laps"], 5)
        # deszcz jest wolniejszy niz sucho o wiecej niz 3 s
        self.assertGreater(conditions["wet"]["avg_ms"] - conditions["dry"]["avg_ms"],
                           3000.0)

    def test_degradation_per_condition_differs(self):
        conditions = mixed_analysis()["conditions"]
        dry = conditions["dry"]["degradation_ms_per_lap"]
        wet = conditions["wet"]["degradation_ms_per_lap"]
        self.assertIsNotNone(dry)
        self.assertIsNotNone(wet)
        self.assertGreater(dry, 0.0)
        self.assertGreater(wet, dry)

    def test_parser_fills_rain_from_weather_byte(self):
        adapter = F1UdpAdapter()
        adapter.feed(f1_session_packet(air=25, track=32))
        frames = adapter.feed(f1_telemetry_packet())
        # bajt 29 = 0 -> clear (sucho)
        self.assertEqual(frames[0].rain_intensity, 0.0)

        packet = bytearray(f1_session_packet(air=25, track=32))
        packet[29] = 3                   # light rain
        adapter = F1UdpAdapter()
        adapter.feed(bytes(packet))
        frames = adapter.feed(f1_telemetry_packet())
        self.assertEqual(frames[0].rain_intensity, 0.5)

    def test_condition_of_lap(self):
        data = mixed_analysis()
        laps = {lap["number"]: lap for lap in data["laps"]}
        self.assertIsNotNone(laps[5]["rain"])
        self.assertEqual(laps[5]["rain"], 0.0)
        self.assertEqual(laps[20]["rain"], 0.5)


class TestFuelRegression(unittest.TestCase):
    def test_two_coefficients_from_dry_laps(self):
        conditions = mixed_analysis()["conditions"]
        dry = conditions["dry"]
        self.assertIsNotNone(dry["tyre_ms_per_lap"])
        self.assertIsNotNone(dry["fuel_ms_per_l"])
        # opona: dodatnia degradacja; paliwo: kazdy litr to dodatkowy czas
        self.assertGreater(dry["tyre_ms_per_lap"], 0.0)
        self.assertGreater(dry["fuel_ms_per_l"], 0.0)
        self.assertLess(abs(dry["fuel_ms_per_l"]), 1000.0)
        self.assertIsNone(dry["note"])

    def test_too_few_laps_shows_note_and_tyre_only(self):
        wet = mixed_analysis()["conditions"]["wet"]
        self.assertLess(wet["laps"], MIN_FIT_LAPS)
        self.assertIsNone(wet["tyre_ms_per_lap"])
        self.assertIsNone(wet["fuel_ms_per_l"])
        self.assertIn("Za malo danych", wet["note"])
        self.assertIn(str(wet["laps"]), wet["note"])
        self.assertIsNotNone(wet["tyre_only_ms_per_lap"])

    def test_collinear_data_is_reported_not_guessed(self):
        # Wiek opony i paliwo ida w parze: regresja nie moze ich rozdzielic.
        laps = []
        for index in range(12):
            lap = type("L", (), {})()
            lap.tyre_age = index
            lap.fuel_start_l = 50.0 - index * 1.7
            lap.time_ms = 90000 + index * 120
            lap.clean = True
            laps.append(lap)
        result = fit_pace(laps)
        self.assertEqual(result["laps"], 12)
        self.assertIsNotNone(result["note"])
        self.assertIn("wspolliniowe", result["note"].lower())
        self.assertIsNone(result["fuel_ms_per_l"])

    def test_fit_needs_ten_laps(self):
        laps = []
        for index in range(9):
            lap = type("L", (), {})()
            lap.tyre_age = index % 3
            lap.fuel_start_l = 50.0 - index
            lap.time_ms = 90000 + index * 90
            lap.clean = True
            laps.append(lap)
        result = fit_pace(laps)
        self.assertIsNone(result["tyre_ms_per_lap"])
        self.assertIn("9 czystych okrazen", result["note"])


class TestPitWindowWithWeather(unittest.TestCase):
    def test_mixed_stint_uses_dry_segment_only(self):
        data = mixed_analysis()
        notes = roles.pit_team(data)
        text = " ".join(note.text for note in notes)
        self.assertIn("miesza warunki", text)
        self.assertIn("odcinka suchego", text)

        stint = data["stints"][1]
        dry = next(s for s in stint["segments"] if s["condition"] == "sucho")
        # okno liczone z odcinka suchego, nie z calego stintu
        mixed_slope = stint["degradation_ms_per_lap"]
        dry_slope = dry["degradation_ms_per_lap"]
        self.assertNotAlmostEqual(mixed_slope, dry_slope, places=1)
        window_note = next(note for note in notes
                           if "granice oplacalnosci" in note.text)
        window = float(window_note.text.split("oplacalnosci ")[1].split(" ")[0])
        self.assertGreater(window, 2.0)
        self.assertLess(window, 60.0)

    def test_role_engineer_reports_both_conditions(self):
        text = " ".join(note.text for note in roles.race_engineer(mixed_analysis()))
        self.assertIn("Na sucho", text)
        self.assertIn("Na deszcz", text)
        self.assertIn("s/L", text)          # wspolczynnik paliwa


class TestSectionsInReport(unittest.TestCase):
    def test_sections_in_text_and_json(self):
        report = mixed_report()
        text = report.to_text(include_roles=False)
        self.assertIn("=== Odcinki ===", text)
        self.assertIn("Odniesienie: okrazenie #14", text)
        self.assertIn("Strata na sektor", text)
        data = json.loads(json.dumps(report.to_dict(include_roles=False)))
        self.assertTrue(data["sections"]["available"])
        self.assertEqual(data["sections"]["reference_lap"], 14)
        self.assertGreaterEqual(len(data["sections"]["sections"]), 5)

    def test_coach_first_note_is_worst_section(self):
        data = mixed_analysis()
        notes = roles.coach(data)
        worst = data["sections"]["sections"][0]
        first = notes[0].text
        self.assertIn(f"{worst['start_m']:.0f}-{worst['end_m']:.0f} m", first)
        self.assertIn("m", first)
        self.assertEqual(notes[0].priority, "wysokie")

    def test_monza_fixture_explains_missing_distance(self):
        data = analyse(read_frames(MONZA)).to_dict(include_roles=False)
        self.assertFalse(data["sections"]["available"])
        self.assertIn("probek dystansu", data["sections"]["note"])
        # role nadal dzialaja i mowia o braku probek
        notes = roles.coach(data)
        self.assertIn("probek dystansu", notes[0].text)
        self.assertIn("3", notes[0].text)


if __name__ == "__main__":
    unittest.main()
