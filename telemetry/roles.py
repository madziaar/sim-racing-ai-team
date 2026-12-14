"""Role zespolu: kazda rola czyta wynik `race_analysis` i mowi, co widzi.

Wejscie: dict z `RaceReport.to_dict()` (`telemetry/race_analysis.py`).
Wyjscie: lista `Note` - jedno zdanie, konkret, liczba i priorytet.

Role:

- `race_engineer`  - stinty, degradacja, paliwo, ERS, V-max,
- `coach`          - gdzie traci czas i co trenowac,
- `pit_team`       - zjazdy: potrzebny, za wczesny, za pozny, okno,
- `setup_advisor`  - kierunki zmian w setupie (bez zapisu do gry).

Zasada: nie ma uwagi bez liczby. Gdy danych brakuje, rola mowi o braku,
a nie zgaduje.
"""

from __future__ import annotations

import statistics
from dataclasses import dataclass

from . import lap_filters

PRIORITIES = ("wysokie", "srednie", "niskie")

SETUP_DISCLAIMER = (
    "Zapisu setupu do gry nie robimy: F1 24, GT7 i ACC nie przyjmuja setupu "
    "z zewnatrz. To sa rekomendacje do recznego wpisania w garazu."
)


@dataclass
class Note:
    """Jedna uwaga roli."""

    priority: str
    text: str

    def __post_init__(self) -> None:
        if self.priority not in PRIORITIES:
            raise ValueError(f"nieznany priorytet: {self.priority}")

    def as_dict(self) -> dict:
        return {"priority": self.priority, "text": self.text}

    def __str__(self) -> str:
        return f"[{self.priority}] {self.text}"


# --- pomocnicze ---

def fmt_ms(ms: float | None) -> str:
    if ms is None:
        return "-"
    total = int(round(ms))
    minutes, rest = divmod(total, 60000)
    seconds, milli = divmod(rest, 1000)
    if minutes:
        return f"{minutes}:{seconds:02d}.{milli:03d}"
    return f"{seconds}.{milli:03d} s"


def _laps(data: dict) -> dict:
    return {lap["number"]: lap for lap in data.get("laps") or []
            if lap.get("number") is not None}


def _timed(data: dict) -> list[dict]:
    return [lap for lap in data.get("laps") or [] if lap.get("time_ms")]


def _clean(data: dict) -> list[dict]:
    """Okrazenia do statystyki: bez zjazdu, bez flagi, bez korka."""
    return [lap for lap in _timed(data) if lap_filters.is_clean_dict(lap)]


def _best_lap(data: dict) -> dict | None:
    number = (data.get("best_lap") or {}).get("number")
    return _laps(data).get(number)


def _stint_laps(data: dict, stint: dict) -> list[dict]:
    first, last = stint.get("first_lap"), stint.get("last_lap")
    if first is None or last is None:
        return []
    return [lap for number, lap in sorted(_laps(data).items())
            if first <= number <= last and lap.get("time_ms")]


def _pace(data: dict, stint: dict | None) -> float | None:
    """Srednia czysta stintu, bez okrazenia wyjazdowego z boxow."""
    if not stint:
        return None
    laps = _stint_laps(data, stint)
    if laps and laps[0].get("pit_out"):
        laps = laps[1:]
    times = [lap["time_ms"] for lap in laps if not lap.get("pit_in")]
    return sum(times) / len(times) if times else None


def _sector_best(data: dict, key: str) -> float | None:
    values = [lap[key] for lap in _clean(data) if lap.get(key)]
    return min(values) if values else None


def _context_laps(data: dict) -> list[dict]:
    """Czyste okrazenia stintu z najlepszym okrazeniem.

    Porownywanie sektorow przez caly wyscig myli pogode: deszcz i sucho to
    inne warunki. Dlatego srednia liczymy w obrebie jednego stintu.
    """
    best = _best_lap(data)
    clean = _clean(data)
    if not best:
        return clean
    for stint in data.get("stints") or []:
        first, last = stint.get("first_lap"), stint.get("last_lap")
        if first is None or last is None:
            continue
        if first <= best["number"] <= last:
            inside = [lap for lap in clean if first <= lap["number"] <= last]
            if inside:
                return inside
    return clean


SECTORS = (("sector1_ms", "Sektor 1"), ("sector2_ms", "Sektor 2"),
           ("sector3_ms", "Sektor 3"))


# --- role ---

def race_engineer(analysis: dict) -> list[Note]:
    """Stinty, degradacja, paliwo, ERS, V-max - decyzje na kolejny przejazd."""
    notes: list[Note] = []
    stints = analysis.get("stints") or []

    degradations = [(s["degradation_ms_per_lap"], s) for s in stints
                    if s.get("degradation_ms_per_lap") is not None]
    if degradations:
        slope, stint = max(degradations, key=lambda pair: pair[0])
        notes.append(Note(
            "wysokie" if slope >= 300 else "srednie",
            f"Najwieksza degradacja na stincie {stint['index']} "
            f"({stint.get('compound') or '?'}): {slope / 1000:+.3f} s na okrazenie "
            f"przez {stint.get('laps')} okrazen."))

    if stints:
        parts = ", ".join(
            f"#{s.get('first_lap')}-{s.get('last_lap')} "
            f"{s.get('compound') or '?'} {fmt_ms(s.get('avg_ms'))}"
            for s in stints)
        notes.append(Note(
            "niskie",
            f"{len(stints)} stinty, srednie czyste okrazenia: {parts}."))

    conditions = analysis.get("conditions") or {}
    for key, label in (("dry", "sucho"), ("wet", "deszcz")):
        stats = conditions.get(key)
        if not stats:
            continue
        if stats.get("tyre_ms_per_lap") is not None:
            notes.append(Note(
                "srednie",
                f"Na {label} ({stats['laps']} okr., sr. "
                f"{fmt_ms(stats['avg_ms'])}): opona "
                f"{stats['tyre_ms_per_lap'] / 1000:+.3f} s/okr., paliwo "
                f"{stats['fuel_ms_per_l'] / 1000:+.3f} s/L."))
        else:
            slope = stats.get("degradation_ms_per_lap")
            slope_text = (f"{slope / 1000:+.3f} s/okr." if slope is not None
                          else "brak liczby")
            notes.append(Note(
                "srednie",
                f"Na {label} ({stats['laps']} okr.): degradacja opony "
                f"{slope_text}; {stats.get('note') or 'bez podzialu na paliwo'}"))

    fuel = analysis.get("fuel") or {}
    per_lap = fuel.get("per_lap_l")
    left = fuel.get("laps_left")
    if per_lap:
        end = fuel.get("end_l") or 0.0
        start = fuel.get("start_l") or 0.0
        if left is not None and left < 2.0:
            notes.append(Note(
                "wysokie",
                f"Paliwo {start:.1f} -> {end:.1f} L, {per_lap:.2f} L na okrazenie: "
                f"zapas {left:.1f} okrazenia. To koniec bez marginesu."))
        elif left is not None:
            notes.append(Note(
                "srednie",
                f"Paliwo {start:.1f} -> {end:.1f} L, {per_lap:.2f} L na okrazenie, "
                f"zapas {left:.1f} okrazenia."))
        else:
            notes.append(Note(
                "srednie",
                f"Paliwo {start:.1f} -> {end:.1f} L, {per_lap:.2f} L na okrazenie."))

    ers = analysis.get("ers") or {}
    if ers.get("best_lap_kj") is not None:
        notes.append(Note(
            "srednie",
            f"ERS {ers['best_lap_kj']:.0f} kJ na najlepszym okrazeniu, "
            f"{ers.get('total_kj') or 0:.0f} kJ w calym wyscigu."))

    vmax = analysis.get("vmax_kmh")
    best_vmax = analysis.get("best_lap_vmax_kmh")
    if vmax and best_vmax:
        gap = vmax - best_vmax
        notes.append(Note(
            "wysokie" if gap >= 15 else "niskie",
            f"V-max {vmax:.0f} km/h w wyscigu, {best_vmax:.0f} km/h na najlepszym "
            f"okrazeniu: {gap:.0f} km/h roznicy."))
    return notes


def coach(analysis: dict) -> list[Note]:
    """Gdzie traci czas: sektory, okrazenia odstawajace, spadek po zjezdzie."""
    notes: list[Note] = []
    sections = analysis.get("sections") or {}
    if sections.get("available") and sections.get("sections"):
        worst = sections["sections"][0]
        notes.append(Note(
            "wysokie",
            f"Najgorszy odcinek: {worst['start_m']:.0f}-{worst['end_m']:.0f} m "
            f"na okrazeniu #{worst['lap_number']}, strata "
            f"{worst['loss_ms'] / 1000:.3f} s wzgledem "
            f"#{sections.get('reference_lap')}."))
    elif sections.get("note"):
        notes.append(Note("niskie", sections["note"]))

    clean = _clean(analysis)
    context = _context_laps(analysis)
    best = _best_lap(analysis)

    if best and clean:
        gaps = []
        for key, name in SECTORS:
            mine, ideal = best.get(key), _sector_best(analysis, key)
            if mine and ideal:
                gaps.append((mine - ideal, name, mine, ideal))
        if gaps:
            gap, name, mine, ideal = max(gaps)
            if gap > 0:
                notes.append(Note(
                    "wysokie" if gap >= 500 else "srednie",
                    f"{name} na najlepszym okrazeniu {fmt_ms(mine)} przy najlepszym "
                    f"sektorze w wyscigu {fmt_ms(ideal)}: strata {gap / 1000:.3f} s."))
            else:
                notes.append(Note(
                    "niskie",
                    "Najlepsze okrazenie ma wszystkie 3 sektory rowne najlepszym "
                    "w wyscigu: 0.000 s straty w sektorach."))

        # Gdzie traci srednio najbardziej - to jest cel treningu.
        # Srednia z jednego stintu (te sama pogoda co najlepsze okrazenie).
        averages = []
        for key, name in SECTORS:
            values = [lap[key] for lap in context if lap.get(key)]
            ideal = _sector_best(analysis, key)
            if values and ideal:
                mean = statistics.mean(values)
                averages.append((mean - ideal, name, mean, ideal))
        if averages:
            gap, name, mean, ideal = max(averages)
            notes.append(Note(
                "wysokie" if gap >= 1000 else "srednie",
                f"{name} srednio {fmt_ms(mean)} przy {fmt_ms(ideal)} mozliwych "
                f"w stincie z najlepszym okrazeniem: {gap / 1000:.3f} s straty "
                f"na okrazeniu."))

    median = analysis.get("median_clean_ms")
    stdev = analysis.get("stdev_clean_ms")
    if median and clean:
        limit = median + (stdev or 0.0)
        slow = [lap for lap in clean if lap["time_ms"] > limit]
        if slow:
            sample = ", ".join(f"#{lap['number']} {fmt_ms(lap['time_ms'])}"
                               for lap in slow[:3])
            notes.append(Note(
                "srednie",
                f"{len(slow)} okrazen powyzej mediany + 1 odchylenia "
                f"({fmt_ms(limit)}): {sample}."))
        else:
            notes.append(Note(
                "niskie",
                f"0 okrazen powyzej {fmt_ms(limit)} (mediana + 1 odchylenie): "
                f"rowne tempo, odchylenie {(stdev or 0) / 1000:.2f} s."))

    stints = analysis.get("stints") or []
    stops_out = [lap for lap in _timed(analysis) if lap.get("pit_out")]
    for stint in stints[1:]:
        out_lap = next((lap for lap in stops_out
                        if lap["number"] == stint.get("first_lap")), None)
        pace = _pace(analysis, stint)
        if out_lap and pace:
            loss = out_lap["time_ms"] - pace
            notes.append(Note(
                "srednie",
                f"Wyjazd z boxow #{out_lap['number']} {fmt_ms(out_lap['time_ms'])} "
                f"przy tempie stintu {fmt_ms(pace)}: strata {loss / 1000:.3f} s."))
    return notes


def _window_slope(notes: list[Note], stint: dict | None) -> float | None:
    """Nachylenie degradacji do okna zjazdu, tylko z odcinka suchego."""
    if not stint:
        return None
    segments = stint.get("segments") or []
    conditions = {s.get("condition") for s in segments if s.get("condition")}
    if len(conditions) <= 1:
        return stint.get("degradation_ms_per_lap")

    parts = ", ".join(f"{s.get('condition')} {s.get('laps')} okr."
                      for s in segments)
    dry = next((s for s in segments if s.get("condition") == "sucho"), None)
    if dry is None:
        notes.append(Note(
            "wysokie",
            f"Stint {stint.get('index')} miesza warunki ({parts}) i nie ma "
            f"odcinka suchego: granicy okna nie licze."))
        return None

    slope = dry.get("degradation_ms_per_lap")
    if slope is None:
        notes.append(Note(
            "wysokie",
            f"Stint {stint.get('index')} miesza warunki ({parts}); odcinek suchy "
            f"ma {dry.get('laps')} okr. - za malo na granice okna. Okna nie licze."))
        return None

    notes.append(Note(
        "wysokie",
        f"Stint {stint.get('index')} miesza warunki ({parts}): okno zjazdu licze "
        f"tylko z odcinka suchego ({dry.get('laps')} okr., "
        f"{slope / 1000:+.3f} s/okr.)."))
    return slope


def pit_team(analysis: dict) -> list[Note]:
    """Zjazdy: koszt, okno, wczesniej czy pozniej."""
    notes: list[Note] = []
    stints = analysis.get("stints") or []
    laps = _laps(analysis)
    stops = [lap for lap in analysis.get("laps") or [] if lap.get("pit_in")]

    if not stops:
        clean = _clean(analysis)
        if clean:
            first, last = clean[0], clean[-1]
            notes.append(Note(
                "srednie",
                f"Brak zjazdow: {len(clean)} czystych okrazen na jednej oponie, "
                f"pierwsze {fmt_ms(first['time_ms'])}, ostatnie "
                f"{fmt_ms(last['time_ms'])} "
                f"({(last['time_ms'] - first['time_ms']) / 1000:+.3f} s)."))
            slope = stints[0].get("degradation_ms_per_lap") if stints else None
            if slope:
                notes.append(Note(
                    "wysokie",
                    f"Przy {slope / 1000:.3f} s na okrazenie opona po "
                    f"{len(clean)} okrazeniach traci "
                    f"{slope * len(clean) / 1000:.2f} s na okrazeniu - zjazdu "
                    f"w tych danych nie bylo."))
        if not notes:
            notes.append(Note("niskie",
                              "Brak danych o zjazdach: 0 okrazen z czasem."))
        return notes

    for index, stop in enumerate(stops):
        in_lap = laps.get(stop["number"])
        out_lap = laps.get(stop["number"] + 1)
        previous = stints[index] if index < len(stints) else None
        following = stints[index + 1] if index + 1 < len(stints) else None
        pace_before = _pace(analysis, previous)
        pace_after = _pace(analysis, following)

        if in_lap and out_lap and pace_before and pace_after:
            loss = ((in_lap["time_ms"] - pace_before)
                    + (out_lap["time_ms"] - pace_after))
            notes.append(Note(
                "wysokie" if loss >= 40000 else "srednie",
                f"Zjazd po #{stop['number']} kosztowal {loss / 1000:.3f} s: "
                f"in-lap {fmt_ms(in_lap['time_ms'])} przy {fmt_ms(pace_before)}, "
                f"out-lap {fmt_ms(out_lap['time_ms'])} przy {fmt_ms(pace_after)}."))

            slope = _window_slope(notes, following)
            length = (following or {}).get("laps")
            if slope and slope > 0 and length:
                # loss i slope sa w ms: okno = ile okrazen placi za zjazd.
                window = loss / slope
                if length < window * 0.8:
                    verdict = "za wczesnie"
                elif length > window * 1.2:
                    verdict = "za pozno"
                else:
                    verdict = "w oknie"
                notes.append(Note(
                    "wysokie",
                    f"Stint {following['index']} mial {length} okrazen; koszt "
                    f"zjazdu {loss / 1000:.1f} s i {slope / 1000:.3f} s na "
                    f"okrazenie daja granice oplacalnosci {window:.0f} okrazen - "
                    f"zjazd {verdict}."))

                rest = max(length - 5, 1)
                saved = slope * 5 / 1000
                notes.append(Note(
                    "srednie",
                    f"Skrocenie stintu {following['index']} o 5 okrazen (do {rest}) "
                    f"oszczedza ok. {saved:.2f} s na degradacji przy koszcie "
                    f"{loss / 1000:.1f} s."))
    return notes


def setup_advisor(analysis: dict) -> list[Note]:
    """Kierunki zmian w setupie. Bez zapisu do gry - patrz SETUP_DISCLAIMER."""
    notes: list[Note] = []
    vmax = analysis.get("vmax_kmh")
    best_vmax = analysis.get("best_lap_vmax_kmh")
    if vmax and best_vmax and vmax - best_vmax >= 5:
        notes.append(Note(
            "wysokie" if vmax - best_vmax >= 15 else "srednie",
            f"Na najlepszym okrazeniu {best_vmax:.0f} km/h przy {vmax:.0f} km/h "
            f"w wyscigu ({vmax - best_vmax:.0f} km/h straty): podejrzenie za duzego "
            f"docisku - sprawdz skrzydla i przelozenia."))

    stints = analysis.get("stints") or []
    degradations = [(s["degradation_ms_per_lap"], s) for s in stints
                    if s.get("degradation_ms_per_lap") is not None]
    if degradations:
        slope, stint = max(degradations, key=lambda pair: pair[0])
        if slope >= 250:
            notes.append(Note(
                "wysokie" if slope >= 400 else "srednie",
                f"Opona {stint.get('compound') or '?'} traci {slope / 1000:.3f} s "
                f"na okrazenie przez {stint.get('laps')} okrazen: za duzo poslizgu - "
                f"mniej szpery, spokojniejsza roznicowka, nizsze cisnienie."))
        else:
            notes.append(Note(
                "niskie",
                f"Opona {stint.get('compound') or '?'} traci tylko "
                f"{slope / 1000:.3f} s na okrazenie: balans opon jest dobry."))

    context = _context_laps(analysis)
    averages = []
    for key, name in SECTORS:
        values = [lap[key] for lap in context if lap.get(key)]
        ideal = _sector_best(analysis, key)
        if values and ideal:
            averages.append((statistics.mean(values) - ideal, name))
    if averages:
        gap, name = max(averages)
        if gap >= 300:
            notes.append(Note(
                "srednie",
                f"{name} traci {gap / 1000:.3f} s srednio na okrazenie: wiecej "
                f"przyczepnosci mechanicznej (ARB, sprezyny, camber) w tym sektorze."))
        else:
            notes.append(Note(
                "niskie",
                f"Najslabszy sektor ({name}) traci {gap / 1000:.3f} s: setup jest "
                f"blisko optimum."))

    if not notes:
        notes.append(Note("niskie",
                          "Za malo danych na rekomendacje setupu: 0 okrazen."))
    return notes


ROLES = (
    ("race_engineer", "Inzynier wyscigowy", race_engineer),
    ("coach", "Coach", coach),
    ("pit_team", "Pit team", pit_team),
    ("setup_advisor", "Setup", setup_advisor),
)


def collect(analysis: dict) -> dict:
    """Wszystkie role -> dict gotowy do JSON."""
    out = {}
    for key, _title, func in ROLES:
        out[key] = [note.as_dict() for note in func(analysis)]
    out["setup_disclaimer"] = SETUP_DISCLAIMER
    return out


def team_text(analysis: dict) -> list[str]:
    """Sekcja "Zespol" do raportu tekstowego."""
    lines = ["", "=== Zespol ==="]
    for key, title, func in ROLES:
        lines.append("")
        lines.append(f"{title}:")
        notes = func(analysis)
        if not notes:
            lines.append("  (brak uwag)")
        for note in notes:
            lines.append(f"  [{note.priority}] {note.text}")
        if key == "setup_advisor":
            lines.append(f"  {SETUP_DISCLAIMER}")
    lines.append("")
    return lines
