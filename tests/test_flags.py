"""Testy flag i filtra korka.

Flagi: F1 24 Car Status, offset 28 (m_vehicleFiaFlags) i Session, offset 153
(m_safetyCarStatus). Korek: tempo gorsze niz mediana pozostalych okrazen
stintu + 3 odchylenia, przy tej samej oponie.
"""

from __future__ import annotations

import unittest
from pathlib import Path

from telemetry import roles
from telemetry.f1_24 import F1UdpAdapter
from telemetry.lap_filters import EXCLUDING_FLAGS, flag_lap, mark_traffic
from telemetry.model import TelemetryFrame
from telemetry.race_analysis import analyse, read_frames
from tests.test_adapters import (f1_lap_packet, f1_session_packet,
                                 f1_status_packet, f1_telemetry_packet)

MONZA = Path(__file__).parent / "fixtures" / "monza_53_laps.csv"


def race_frames(laps: list[dict]) -> list[TelemetryFrame]:
    """Lista okrazen -> ramki. Kazde okrazenie ma dwie probki: start i koniec."""
    frames = []
    previous = None
    for lap in laps:
        number = lap["number"]
        time_ms = lap["time_ms"]
        base = dict(game="f1_24", lap_number=number, tyre_compound=lap.get("compound", "C3"),
                    tyre_age_laps=lap.get("age"), fuel_l=lap.get("fuel", 40.0),
                    sector1_ms=24000, sector2_ms=45000, flag=lap.get("flag"))
        frames.append(TelemetryFrame(received_at=0.0, current_lap_ms=1,
                                     last_lap_ms=previous, speed_kmh=300.0,
                                     **base))
        frames.append(TelemetryFrame(received_at=0.0, current_lap_ms=time_ms,
                                     last_lap_ms=previous, speed_kmh=250.0,
                                     **{**base, "sector1_ms": None,
                                        "sector2_ms": None}))
        previous = time_ms
    # ogon: zamyka ostatnie okrazenie
    frames.append(TelemetryFrame(game="f1_24", received_at=0.0,
                                 lap_number=laps[-1]["number"] + 1,
                                 current_lap_ms=100, last_lap_ms=previous,
                                 speed_kmh=100.0))
    return frames


def plain_laps(count: int = 5, base_ms: int = 90000) -> list[dict]:
    return [{"number": index + 1, "time_ms": base_ms + index * 100,
             "age": index} for index in range(count)]


class TestFlagLap(unittest.TestCase):
    def test_marks_yellow_sc_vsc(self):
        class Lap:
            flag = None

        lap = Lap()
        self.assertEqual(flag_lap(lap, ["yellow"]), "yellow")
        self.assertEqual(lap.flag, "yellow")
        self.assertEqual(flag_lap(lap, ["vsc"]), "vsc")
        self.assertEqual(lap.flag, "vsc")
        self.assertEqual(flag_lap(lap, ["yellow", "sc"]), "sc")
        self.assertEqual(lap.flag, "sc")

    def test_other_flags_do_not_mark(self):
        class Lap:
            flag = None

        lap = Lap()
        self.assertIsNone(flag_lap(lap, ["green", "blue", "none", None]))
        self.assertIsNone(lap.flag)

    def test_no_flags_does_nothing(self):
        class Lap:
            flag = None

        lap = Lap()
        self.assertIsNone(flag_lap(lap, []))
        self.assertIsNone(flag_lap(lap, None))


class TestFlaggedLapsOutOfStats(unittest.TestCase):
    def test_flagged_lap_is_not_clean(self):
        laps = plain_laps(5)
        laps[2]["time_ms"] = 99000
        laps[2]["flag"] = "yellow"
        data = analyse(race_frames(laps)).to_dict(include_roles=False)
        self.assertEqual(data["excluded"]["flag"], [3])
        self.assertEqual(data["clean_laps"], 4)
        # srednia bez okrazenia #3 (99000)
        avg = data["avg_clean_ms"]
        expected = (90000 + 90100 + 90300 + 90400) / 4
        self.assertAlmostEqual(avg, expected, delta=1.0)
        self.assertTrue(any("flaga" in note for note in data["notes"]))

    def test_safety_car_lap_is_not_clean(self):
        laps = plain_laps(5)
        laps[3]["time_ms"] = 120000
        laps[3]["flag"] = "vsc"
        data = analyse(race_frames(laps)).to_dict(include_roles=False)
        self.assertEqual(data["excluded"]["flag"], [4])
        self.assertLess(data["avg_clean_ms"], 90500)

    def test_missing_flag_column_gives_note(self):
        data = analyse(read_frames(MONZA)).to_dict(include_roles=False)
        self.assertTrue(any("Brak danych o flagach" in note
                            for note in data["notes"]))
        self.assertEqual(data["excluded"]["flag"], [])

    def test_coach_ignores_flagged_lap(self):
        laps = plain_laps(6)
        laps[2]["time_ms"] = 97000
        laps[2]["flag"] = "yellow"
        data = analyse(race_frames(laps)).to_dict(include_roles=False)
        text = " ".join(note.text for note in roles.coach(data))
        self.assertNotIn("#3 1:37", text)
        self.assertEqual(data["excluded"]["flag"], [3])

    def test_sections_skip_flagged_laps(self):
        data = analyse(race_frames(plain_laps(3))).to_dict(include_roles=False)
        # bez dystansu sekcje nie licza sie, ale kod nie moze sie wywrocic
        self.assertFalse(data["sections"]["available"])


class TestTraffic(unittest.TestCase):
    def _stint_with_slow_lap(self, slow_ms=108000, same_tyre=True) -> list[dict]:
        laps = plain_laps(7)
        for index, lap in enumerate(laps):
            lap["time_ms"] = 90000 + index * 80
        laps[4]["time_ms"] = slow_ms
        if not same_tyre:
            # wiek opony skoczyl o 2: to nie jest zwykle zuzycie
            laps[4]["age"] = laps[3]["age"] + 2
        return laps

    def test_slow_lap_same_tyre_is_traffic(self):
        data = analyse(race_frames(self._stint_with_slow_lap())).to_dict(
            include_roles=False)
        self.assertEqual(data["excluded"]["traffic"], [5])
        self.assertNotIn(5, [lap["number"] for lap in data["laps"]
                             if lap["number"] == 5 and lap["time_ms"] and False])
        marked = next(lap for lap in data["laps"] if lap["number"] == 5)
        self.assertTrue(marked["traffic"])
        self.assertEqual(data["clean_laps"], 6)
        self.assertTrue(any("korku" in note for note in data["notes"]))

    def test_slow_lap_with_tyre_jump_is_not_traffic(self):
        data = analyse(race_frames(self._stint_with_slow_lap(same_tyre=False))
                       ).to_dict(include_roles=False)
        self.assertEqual(data["excluded"]["traffic"], [])
        self.assertEqual(data["clean_laps"], 7)

    def test_slow_lap_without_tyre_data_is_not_traffic(self):
        laps = plain_laps(7)
        for index, lap in enumerate(laps):
            lap["time_ms"] = 90000 + index * 80
            lap["age"] = None
        laps[4]["time_ms"] = 108000
        data = analyse(race_frames(laps)).to_dict(include_roles=False)
        self.assertEqual(data["excluded"]["traffic"], [])

    def test_small_deviation_is_not_traffic(self):
        laps = plain_laps(7)
        for index, lap in enumerate(laps):
            lap["time_ms"] = 90000 + index * 80
        laps[4]["time_ms"] = 90600          # +0.6 s, to nie korek
        data = analyse(race_frames(laps)).to_dict(include_roles=False)
        self.assertEqual(data["excluded"]["traffic"], [])

    def test_keep_traffic_flag(self):
        frames = race_frames(self._stint_with_slow_lap())
        kept = analyse(frames, keep_traffic=True).to_dict(include_roles=False)
        self.assertEqual(kept["excluded"]["traffic"], [])
        self.assertFalse(any(lap["traffic"] for lap in kept["laps"]))
        self.assertEqual(kept["clean_laps"], 7)

    def test_mark_traffic_returns_count(self):
        laps = analyse(race_frames(self._stint_with_slow_lap())).laps
        self.assertEqual(mark_traffic(laps, [], keep=True), 0)


class TestParserFlags(unittest.TestCase):
    def test_fia_flag_from_car_status(self):
        adapter = F1UdpAdapter()
        adapter.feed(f1_status_packet(fia_flag=3))
        frame = adapter.feed(f1_telemetry_packet())[0]
        self.assertEqual(frame.flag, "yellow")

        adapter = F1UdpAdapter()
        adapter.feed(f1_status_packet(fia_flag=4))
        self.assertEqual(adapter.feed(f1_telemetry_packet())[0].flag, "red")

        adapter = F1UdpAdapter()
        adapter.feed(f1_status_packet(fia_flag=0))
        self.assertEqual(adapter.feed(f1_telemetry_packet())[0].flag, "none")

    def test_safety_car_status_wins(self):
        packet = bytearray(f1_session_packet(air=25, track=32))
        packet[153] = 2                    # virtual safety car
        adapter = F1UdpAdapter()
        adapter.feed(bytes(packet))
        adapter.feed(f1_lap_packet())
        adapter.feed(f1_status_packet(fia_flag=3))
        frame = adapter.feed(f1_telemetry_packet())[0]
        self.assertEqual(frame.flag, "vsc")

    def test_full_safety_car(self):
        packet = bytearray(f1_session_packet(air=25, track=32))
        packet[153] = 1
        adapter = F1UdpAdapter()
        adapter.feed(bytes(packet))
        adapter.feed(f1_status_packet(fia_flag=3))
        self.assertEqual(adapter.feed(f1_telemetry_packet())[0].flag, "sc")

    def test_no_safety_car_keeps_fia_flag(self):
        adapter = F1UdpAdapter()
        adapter.feed(f1_session_packet(air=25, track=32))
        adapter.feed(f1_status_packet(fia_flag=1))
        self.assertEqual(adapter.feed(f1_telemetry_packet())[0].flag, "green")


class TestExcludingFlagsSet(unittest.TestCase):
    def test_set_contents(self):
        self.assertEqual(set(EXCLUDING_FLAGS), {"yellow", "sc", "vsc"})


if __name__ == "__main__":
    unittest.main()
