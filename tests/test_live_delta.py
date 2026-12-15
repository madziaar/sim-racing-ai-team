"""Testy delty na zywo (`telemetry/live_delta.py`).

Okrazenia budujemy z probek co 50 m: czas rosnie z dystansem. Jedna strefa
zwolnienia daje znana strate, wiec wiadomo, jaki komunikat ma wyjsc.
"""

from __future__ import annotations

import unittest

from telemetry.live_delta import LiveDelta, messages_for
from telemetry.model import TelemetryFrame

TRACK = 1000.0


def lap_frames(number: int, total_ms: float, zones=(), step: float = 50.0,
               start_time: float = 0.0) -> list[TelemetryFrame]:
    """Okrazenie jako probki co `step` m. Czas zwrotny rosnie od 0 do total."""
    frames = []
    distance = 0.0
    while distance <= TRACK + 0.1:
        extra = sum(amount * min(max((distance - a) / (b - a), 0.0), 1.0)
                    for a, b, amount in zones)
        time_ms = total_ms * distance / TRACK + extra
        sector = 1 if distance < 330 else 2 if distance < 660 else 3
        frames.append(TelemetryFrame(
            game="f1_24", received_at=0.0, lap_number=number,
            lap_distance_m=distance, current_lap_ms=int(round(time_ms)),
            sector=sector, speed_kmh=200.0))
        distance += step
    return frames


def sections(messages) -> list:
    return [m for m in messages if m.kind == "section"]


class TestReference(unittest.TestCase):
    def test_first_lap_has_no_reference(self):
        live = LiveDelta()
        messages = messages_for(lap_frames(1, 90000.0), live)
        self.assertEqual(sections(messages), [])
        infos = [m for m in messages if m.kind == "info"]
        self.assertEqual(len(infos), 1)
        self.assertIn("Brak wzorca", infos[0].text)
        # po pierwszym okrazeniu wzorzec istnieje
        self.assertIsNotNone(live.reference)
        self.assertEqual(live.reference_lap_ms, 90000)

    def test_messages_need_distance(self):
        live = LiveDelta()
        messages = live.update(None, 1000.0)
        self.assertEqual(messages, [])
        messages = live.update(500.0, None)
        self.assertEqual(messages, [])


class TestDelta(unittest.TestCase):
    def _live_with_reference(self, total_ms=90000.0, zones=()) -> LiveDelta:
        live = LiveDelta()
        live.set_reference_from_frames(lap_frames(1, total_ms, zones=zones),
                                       lap_number=1)
        return live

    def test_loss_is_negative(self):
        live = self._live_with_reference()
        messages = messages_for(lap_frames(2, 91500.0), live)
        section_messages = sections(messages)
        self.assertGreater(len(section_messages), 0)
        self.assertTrue(all(m.delta_ms < 0 for m in section_messages))
        # delta jest narastajaca: po 50 m to 75 ms straty, po 1000 m 1500 ms
        self.assertAlmostEqual(section_messages[0].delta_ms, -75.0, delta=5.0)
        self.assertAlmostEqual(section_messages[-1].delta_ms, -1500.0, delta=10.0)

    def test_gain_is_positive(self):
        live = self._live_with_reference()
        messages = messages_for(lap_frames(2, 89000.0), live)
        section_messages = sections(messages)
        self.assertGreater(len(section_messages), 0)
        self.assertTrue(all(m.delta_ms > 0 for m in section_messages))

    def test_format_has_seconds_and_meters(self):
        live = self._live_with_reference()
        message = sections(messages_for(lap_frames(2, 90500.0), live))[0]
        text = message.text
        self.assertIn(" s @ ", text)
        self.assertTrue(text.endswith(" m"))
        self.assertIn("@ 50 m", text)
        self.assertRegex(text, r"^[+-]?\d+\.\d{3} s @ \d+ m$")

    def test_one_message_per_50_m(self):
        live = LiveDelta()
        live.set_reference_from_frames(lap_frames(1, 90000.0), lap_number=1)
        first = live.update(0.0, 0.0, sector=1, lap_number=2)
        self.assertEqual(first, [])          # start okrazenia to nie granica
        count = len(sections(messages_for(lap_frames(2, 90000.0)[1:], live)))
        self.assertEqual(count, 20)          # 50 m ... 1000 m


class TestNewReference(unittest.TestCase):
    def test_faster_lap_replaces_reference(self):
        live = LiveDelta()
        live.set_reference_from_frames(lap_frames(1, 90000.0),
                                       lap_ms=90000, lap_number=1)
        messages = messages_for(lap_frames(2, 88000.0), live)
        reference_messages = [m for m in messages if m.kind == "reference"]
        self.assertEqual(len(reference_messages), 1)
        self.assertIn("Nowy wzorzec", reference_messages[0].text)
        self.assertEqual(live.reference_lap_ms, 88000)
        self.assertEqual(live.reference_lap_number, 2)

    def test_slower_lap_keeps_reference(self):
        live = LiveDelta()
        live.set_reference_from_frames(lap_frames(1, 90000.0),
                                       lap_ms=90000, lap_number=1)
        messages = messages_for(lap_frames(2, 91000.0), live)
        self.assertEqual([m for m in messages if m.kind == "reference"], [])
        self.assertEqual(live.reference_lap_ms, 90000)

    def test_lap_change_closes_lap(self):
        live = LiveDelta()
        live.set_reference_from_frames(lap_frames(1, 90000.0),
                                       lap_ms=90000, lap_number=1)
        for frame in lap_frames(2, 88000.0):
            live.feed(frame)
        # nowe okrazenie: pierwsza probka lap 3 zamyka lap 2
        messages = live.update(0.0, 0.0, sector=1, lap_number=3)
        self.assertTrue(any(m.kind == "reference" for m in messages))


class TestSectors(unittest.TestCase):
    def test_sector_summary_at_lap_end(self):
        live = LiveDelta()
        live.set_reference_from_frames(lap_frames(1, 90000.0),
                                       lap_ms=90000, lap_number=1)
        messages = messages_for(lap_frames(2, 91000.0), live)
        sector_messages = [m for m in messages if m.kind == "sector"]
        self.assertEqual(len(sector_messages), 3)
        self.assertEqual([m.sector for m in sector_messages], [1, 2, 3])
        for message in sector_messages:
            self.assertRegex(message.text, r"^Sektor [123]: [+-]\d+\.\d{3} s$")
        # suma sektorow to strata calego okrazenia (1000 ms)
        total = sum(m.delta_ms for m in sector_messages)
        self.assertAlmostEqual(total, -1000.0, delta=60.0)

    def test_new_lap_starts_clean(self):
        live = LiveDelta()
        live.set_reference_from_frames(lap_frames(1, 90000.0),
                                       lap_ms=90000, lap_number=1)
        messages_for(lap_frames(2, 90000.0), live)
        self.assertEqual(live._sector_delta, {})
        self.assertEqual(live._samples, [])


if __name__ == "__main__":
    unittest.main()
