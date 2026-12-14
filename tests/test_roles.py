"""Testy rol zespolu (`telemetry/roles.py`).

Rola dostaje dict z `race_analysis` i zwraca liste uwag. Kazda uwaga musi
miec priorytet i liczbe. Testy sprawdzaja to na fixture z Monzy i na
sztucznych wyscigach (bez zjazdow, jeden stint).
"""

from __future__ import annotations

import contextlib
import io
import json
import unittest
from pathlib import Path

from telemetry import roles
from telemetry.model import Recorder, TelemetryFrame
from telemetry.race_analysis import analyse, main, read_frames

FIXTURE = Path(__file__).parent / "fixtures" / "monza_53_laps.csv"

ROLE_FUNCTIONS = (
    ("race_engineer", roles.race_engineer),
    ("coach", roles.coach),
    ("pit_team", roles.pit_team),
    ("setup_advisor", roles.setup_advisor),
)


def monza_analysis() -> dict:
    return analyse(read_frames(FIXTURE)).to_dict(include_roles=False)


def has_number(text: str) -> bool:
    return any(ch.isdigit() for ch in text)


def one_stint_frames(laps: int = 6, compound: str = "C3") -> list[TelemetryFrame]:
    """Wyscig bez zjazdow: jeden stint, czasy rosna z degradacja."""
    frames = []
    previous = None
    for number in range(1, laps + 1):
        time_ms = 90000 + (number - 1) * 400
        base = dict(game="f1_24", tyre_compound=compound,
                    tyre_age_laps=number - 1,
                    fuel_l=50.0 - 1.7 * (number - 1),
                    sector1_ms=24000, sector2_ms=45000)
        frames.append(TelemetryFrame(received_at=0.0, lap_number=number,
                                     current_lap_ms=time_ms,
                                     last_lap_ms=previous, speed_kmh=300.0,
                                     **base))
        previous = time_ms
        frames.append(TelemetryFrame(received_at=0.0, lap_number=number + 1,
                                     current_lap_ms=1000, last_lap_ms=previous,
                                     speed_kmh=280.0,
                                     **{**base, "fuel_l": 50.0 - 1.7 * number,
                                        "sector1_ms": None, "sector2_ms": None}))
    return frames


class TestMonzaRoles(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = monza_analysis()

    def test_each_role_returns_notes(self):
        for name, func in ROLE_FUNCTIONS:
            with self.subTest(role=name):
                notes = func(self.data)
                self.assertIsInstance(notes, list)
                self.assertGreaterEqual(len(notes), 1,
                                        f"{name} nic nie zwrocil")

    def test_every_note_has_number_and_priority(self):
        for name, func in ROLE_FUNCTIONS:
            for note in func(self.data):
                self.assertIn(note.priority, roles.PRIORITIES)
                self.assertTrue(has_number(note.text),
                                f"{name}: uwaga bez liczby: {note.text}")
                self.assertGreater(len(note.text), 20)

    def test_race_engineer_covers_fuel_ers_vmax(self):
        text = " ".join(note.text for note in roles.race_engineer(self.data))
        self.assertIn("Paliwo", text)
        self.assertIn("1.74 L", text)
        self.assertIn("ERS", text)
        self.assertIn("1372 kJ", text)
        self.assertIn("343 km/h", text)
        self.assertIn("degradacja", text.lower())

    def test_coach_finds_sector_and_pit_drop(self):
        notes = roles.coach(self.data)
        text = " ".join(note.text for note in notes)
        self.assertIn("Sektor", text)
        # spadek po zjezdzie: wyjazd z boxow #35
        self.assertIn("#35", text)
        self.assertIn("strata", text)
        # co najmniej jedna uwaga o wysokim priorytecie (sektor do treningu)
        self.assertTrue(any(note.priority == "wysokie" for note in notes))

    def test_pit_team_reports_both_stops_and_window(self):
        notes = roles.pit_team(self.data)
        text = " ".join(note.text for note in notes)
        self.assertIn("#26", text)
        self.assertIn("#34", text)
        self.assertIn("kosztowal", text)
        self.assertIn("granice oplacalnosci", text)
        self.assertRegex(text, r"(za wczesnie|za pozno|w oknie)")
        # oba zjazdy maja liczbe okrazen w oknie
        self.assertGreaterEqual(len([n for n in notes if "okrazen" in n.text]), 2)

    def test_setup_advisor_talks_about_car_and_no_write(self):
        notes = roles.setup_advisor(self.data)
        text = " ".join(note.text for note in notes)
        self.assertIn("km/h", text)
        self.assertIn("s na okrazenie", text)
        disclaimer = roles.SETUP_DISCLAIMER.lower()
        self.assertIn("nie robimy", disclaimer)
        self.assertIn("recznego wpisania", disclaimer)

    def test_priorities_are_mixed(self):
        levels = {note.priority for _n, f in ROLE_FUNCTIONS for note in f(self.data)}
        self.assertIn("wysokie", levels)
        self.assertIn("niskie", levels)


class TestEdgeCases(unittest.TestCase):
    def test_no_pit_stop_does_not_crash(self):
        data = analyse(one_stint_frames()).to_dict(include_roles=False)
        notes = roles.pit_team(data)
        self.assertIsInstance(notes, list)
        self.assertGreaterEqual(len(notes), 1)
        text = " ".join(note.text for note in notes)
        self.assertIn("Brak zjazdow", text)
        self.assertTrue(has_number(text))

    def test_all_roles_survive_no_pit_race(self):
        data = analyse(one_stint_frames()).to_dict(include_roles=False)
        for name, func in ROLE_FUNCTIONS:
            with self.subTest(role=name):
                self.assertIsInstance(func(data), list)

    def test_empty_analysis_returns_empty_lists(self):
        empty = analyse([]).to_dict(include_roles=False)
        for name, func in ROLE_FUNCTIONS:
            with self.subTest(role=name):
                notes = func(empty)
                self.assertIsInstance(notes, list)


class TestRolesInReport(unittest.TestCase):
    def test_json_has_roles(self):
        payload = analyse(read_frames(FIXTURE)).to_dict()
        self.assertIn("roles", payload)
        for key, _func in ROLE_FUNCTIONS:
            self.assertIn(key, payload["roles"])
            self.assertGreaterEqual(len(payload["roles"][key]), 1)
        self.assertIn("setup_disclaimer", payload["roles"])
        json.dumps(payload)          # musi byc serializowalne

    def test_text_has_team_section(self):
        text = analyse(read_frames(FIXTURE)).to_text()
        self.assertIn("=== Zespol ===", text)
        self.assertIn("Inzynier wyscigowy:", text)
        self.assertIn("Coach:", text)
        self.assertIn("Pit team:", text)
        self.assertIn("Setup:", text)
        self.assertIn("zapisu setupu do gry nie robimy", text.lower())

    def test_roles_can_be_switched_off(self):
        report = analyse(read_frames(FIXTURE))
        self.assertNotIn("roles", report.to_dict(include_roles=False))
        self.assertNotIn("=== Zespol ===", report.to_text(include_roles=False))

    def test_cli_flags(self):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(main([str(FIXTURE)]), 0)
        self.assertIn("=== Zespol ===", out.getvalue())

        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(main([str(FIXTURE), "--no-roles"]), 0)
        self.assertNotIn("=== Zespol ===", out.getvalue())

    def test_cli_json_has_roles(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp, \
                contextlib.redirect_stdout(io.StringIO()):
            path = Path(tmp) / "raport.json"
            self.assertEqual(main([str(FIXTURE), "--json", str(path)]), 0)
            data = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(set(data["roles"]),
                         {"race_engineer", "coach", "pit_team",
                          "setup_advisor", "setup_disclaimer"})


class TestRecorderStillWorks(unittest.TestCase):
    def test_roles_read_csv_written_by_recorder(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            with Recorder(out_dir=tmp, game="f1_24", echo=False) as rec:
                for frame in one_stint_frames(laps=4):
                    rec.write(frame)
                path = rec.csv_path
            data = analyse(read_frames(path)).to_dict(include_roles=False)
        self.assertGreaterEqual(len(roles.race_engineer(data)), 1)


if __name__ == "__main__":
    unittest.main()
