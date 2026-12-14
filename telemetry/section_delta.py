"""Delta czasu po odcinkach drogi: gdzie dokladnie tracisz.

Dla najlepszego okrazenia i dla kazdego innego okrazenia liczymy czas
przejazdu kazdych 50 m toru. Roznica `moj odcinek - odcinek odniesienia`
to strata w tym miejscu. Czas jest interpolowany liniowo miedzy probkami,
wiec blad jest mniejszy niz odstep probek.

Wymagania: probki musza miec `lap_distance_m` i `current_lap_ms`. Przy 20 Hz
odstep to ok. 5-15 m. Plik z 3 probkami na okrazenie nie nadaje sie do tego
(dlatego jest prog `MIN_SAMPLES_PER_LAP`).

Uzycie:

    from telemetry.section_delta import analyse
    wynik = analyse(frames, step_m=50.0, worst=10)
"""

from __future__ import annotations

import bisect
import statistics

STEP_M = 50.0
MIN_SAMPLES_PER_LAP = 20
WORST_COUNT = 10

SECTOR_NAMES = {1: "S1", 2: "S2", 3: "S3"}


def _lap_samples(frames) -> dict:
    """{numer okrazenia: [(dystans_m, czas_ms, sektor), ...]} posortowane."""
    groups: dict[int, list] = {}
    for frame in frames:
        number = frame.lap_number
        distance = frame.lap_distance_m
        time_ms = frame.current_lap_ms
        if number is None or distance is None or time_ms is None:
            continue
        groups.setdefault(number, []).append(
            (float(distance), float(time_ms), frame.sector))

    out = {}
    for number, samples in groups.items():
        samples.sort(key=lambda item: item[0])
        clean = []
        last_distance = None
        for distance, time_ms, sector in samples:
            if last_distance is not None and distance <= last_distance:
                continue        # ten sam dystans albo cofniecie (nowe okrazenie)
            clean.append((distance, time_ms, sector))
            last_distance = distance
        if len(clean) >= 2:
            out[number] = clean
    return out


def _lap_rain(frames) -> dict:
    out = {}
    for frame in frames:
        if frame.lap_number is None or frame.rain_intensity is None:
            continue
        out[frame.lap_number] = frame.rain_intensity
    return out


def _condition(rain: float | None) -> str | None:
    if rain is None:
        return None
    return "sucho" if rain <= 0.0 else "deszcz"


def _time_at(samples: list, distance: float) -> float | None:
    """Czas w danym dystansie, interpolacja liniowa miedzy probkami."""
    if not samples:
        return None
    positions = [item[0] for item in samples]
    if distance < positions[0] or distance > positions[-1]:
        return None
    index = bisect.bisect_left(positions, distance)
    if index == 0:
        return samples[0][1]
    if index >= len(samples):
        return samples[-1][1]
    d0, t0, _ = samples[index - 1]
    d1, t1, _ = samples[index]
    if d1 == d0:
        return t1
    return t0 + (t1 - t0) * (distance - d0) / (d1 - d0)


def _sector_at(samples: list, distance: float) -> int | None:
    for d, _t, sector in samples:
        if d >= distance:
            return sector
    return samples[-1][2] if samples else None


def analyse(frames, step_m: float = STEP_M, worst: int = WORST_COUNT,
            min_samples: int = MIN_SAMPLES_PER_LAP,
            exclude: set | None = None) -> dict:
    """Policz delty po odcinkach. Zwraca dict gotowy do JSON.

    `exclude` to numery okrazen do pominiecia (in-lap i out-lap): na nich auto
    jedzie inaczej, a porownanie z okrazeniem referencyjnym nie ma sensu.
    """
    result = {
        "available": False,
        "reference_lap": None,
        "step_m": step_m,
        "laps_compared": 0,
        "track_length_m": None,
        "sections": [],
        "sector_loss_ms": [],
        "note": None,
    }

    laps = _lap_samples(frames)
    if exclude:
        laps = {number: samples for number, samples in laps.items()
                if number not in exclude}
    if len(laps) < 2:
        result["note"] = ("Za malo okrazen z dystansem: "
                          f"{len(laps)} (potrzeba co najmniej 2).")
        return result

    counts = sorted(len(samples) for samples in laps.values())
    median_samples = counts[len(counts) // 2]
    if median_samples < min_samples:
        result["note"] = (
            f"Za malo probek dystansu: {median_samples} na okrazenie "
            f"(potrzeba {min_samples}). Zbierz dane z 20 Hz, wtedy odcinek "
            f"50 m ma 5-15 probek.")
        return result

    track_length = max(samples[-1][0] for samples in laps.values())
    complete = {number: samples for number, samples in laps.items()
                if len(samples) >= min_samples
                and samples[-1][0] >= track_length * 0.97}
    if len(complete) < 2:
        result["note"] = ("Za malo pelnych okrazen: "
                          f"{len(complete)} (potrzeba co najmniej 2).")
        return result

    reference = min(complete,
                    key=lambda number: complete[number][-1][1])

    # Porownujemy tylko okrazenia w tych samych warunkach: deszcz i sucho to
    # rozne czasy na tym samym kawalku toru. Referencja jest najszybsza.
    rains = _lap_rain(frames)
    reference_condition = _condition(rains.get(reference))
    same_condition = {number: samples for number, samples in complete.items()
                      if _condition(rains.get(number)) == reference_condition}
    skipped = len(complete) - len(same_condition)
    if len(same_condition) < 2:
        result["note"] = ("Za malo okrazen w tych samych warunkach "
                          f"({len(same_condition)} z {len(complete)}).")
        return result
    complete = same_condition
    reference_samples = complete[reference]

    starts = []
    distance = 0.0
    while distance + step_m <= track_length:
        starts.append(distance)
        distance += step_m

    losses = []                     # (strata_ms, start_m, numer okrazenia)
    sector_sums: dict[int, list] = {}   # sektor -> [straty po okrazeniach]
    for number, samples in complete.items():
        if number == reference:
            continue
        per_sector: dict[int, float] = {}
        for start in starts:
            mine_a = _time_at(samples, start)
            mine_b = _time_at(samples, start + step_m)
            ref_a = _time_at(reference_samples, start)
            ref_b = _time_at(reference_samples, start + step_m)
            if None in (mine_a, mine_b, ref_a, ref_b):
                continue
            loss = (mine_b - mine_a) - (ref_b - ref_a)
            losses.append((loss, start, number))
            sector = _sector_at(samples, start)
            if sector is not None:
                per_sector[sector] = per_sector.get(sector, 0.0) + loss
        for sector, value in per_sector.items():
            sector_sums.setdefault(sector, []).append(value)

    losses.sort(key=lambda item: item[0], reverse=True)
    result.update({
        "available": True,
        "reference_lap": reference,
        "track_length_m": round(track_length, 1),
        "laps_compared": len(complete) - 1,
        "sections": [
            {"start_m": round(start, 1), "end_m": round(start + step_m, 1),
             "lap_number": number, "loss_ms": round(loss, 1)}
            for loss, start, number in losses[:worst] if loss > 0
        ],
        "condition": reference_condition,
        "skipped_other_condition": skipped,
        "sector_loss_ms": [
            {"sector": sector, "name": SECTOR_NAMES.get(sector, str(sector)),
             "loss_ms": round(statistics.mean(values), 1)}
            for sector, values in sorted(sector_sums.items())
        ],
    })
    return result


def worst_sections(result: dict, count: int = 5) -> list[dict]:
    return (result.get("sections") or [])[:count]


def summary_line(result: dict) -> str:
    """Jedno zdanie o odcinkach - do rolek i raportu."""
    if not result.get("available"):
        return result.get("note") or "Brak analizy odcinkow."
    sections = result.get("sections") or []
    if not sections:
        return (f"Brak odcinkow ze strata: okrazenia sa rowne odcinkowi "
                f"odniesienia (#{result.get('reference_lap')}).")
    worst = sections[0]
    return (f"Najwiecej tracisz na odcinku "
            f"{worst['start_m']:.0f}-{worst['end_m']:.0f} m na okrazeniu "
            f"#{worst['lap_number']}: {worst['loss_ms'] / 1000:.3f} s.")
