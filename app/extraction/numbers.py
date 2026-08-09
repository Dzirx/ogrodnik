"""Etap 4 (architektura, sekcja 8): deterministyczni kandydaci liczb.

Kod znajduje liczby, zakresy i proporcje z pozycja w tekscie - nie
interpretuje ich znaczenia. LLM (Etap 5) wybiera, ktory kandydat odpowiada
jakiemu pojeciu i warunkowi; nigdy nie zwraca wlasnych liczb.
"""

import re
from dataclasses import dataclass

NUMBER = r"\d+(?:[.,]\d+)?"

# Sortowanie po dlugosci malejaco: w alternacji regex pierwszy dopasowany
# wariant wygrywa, wiec dluzszy token (np. "mm") musi byc przed krotszym ("m").
_UNITS = sorted(
    {"°C", "degC", "cm", "mm", "m", "dni", "dzień", "tydzień", "tygodni", "godzina", "godzin", "%"},
    key=len,
    reverse=True,
)
_UNIT_ALT = "|".join(re.escape(u) for u in _UNITS)
# (?!\w) zamiast \b - \b zawodzi dla "%" (symbol bez koncowego znaku slowa)
_UNIT_SUFFIX = rf"(?:\s*({_UNIT_ALT}))?(?!\w)"
_PH_PREFIX = r"(?:(pH)\s*)?"

RATIO_RE = re.compile(rf"({NUMBER})\s*[x×]\s*({NUMBER}){_UNIT_SUFFIX}", re.IGNORECASE)
RANGE_RE = re.compile(rf"{_PH_PREFIX}({NUMBER})\s*[-–—]\s*({NUMBER}){_UNIT_SUFFIX}", re.IGNORECASE)
# "od X do Y" - polski zapis zakresu bez myslnika (np. "pH od 5,5 do 5,8").
WORD_RANGE_RE = re.compile(
    rf"{_PH_PREFIX}od\s+({NUMBER})\s+do\s+({NUMBER}){_UNIT_SUFFIX}", re.IGNORECASE
)
SCALAR_RE = re.compile(rf"{_PH_PREFIX}({NUMBER}){_UNIT_SUFFIX}", re.IGNORECASE)


@dataclass
class NumberCandidate:
    index: int
    raw: str
    start: int
    end: int
    parsed: dict


def _to_float(raw: str) -> float:
    return float(raw.replace(",", "."))


def find_number_candidates(text: str) -> list[NumberCandidate]:
    claimed: list[tuple[int, int]] = []

    def is_free(start: int, end: int) -> bool:
        return not any(start < e and end > s for s, e in claimed)

    matches: list[tuple[int, int, str, dict]] = []

    for m in RATIO_RE.finditer(text):
        left, right, unit = m.groups()
        matches.append(
            (m.start(), m.end(), m.group(0), {"type": "ratio", "left": _to_float(left), "right": _to_float(right), "unit": unit})
        )
        claimed.append((m.start(), m.end()))

    for m in RANGE_RE.finditer(text):
        if not is_free(m.start(), m.end()):
            continue
        ph, lo, hi, unit = m.groups()
        matches.append(
            (
                m.start(),
                m.end(),
                m.group(0),
                {"type": "range", "min": _to_float(lo), "max": _to_float(hi), "unit": unit or ("pH" if ph else None)},
            )
        )
        claimed.append((m.start(), m.end()))

    for m in WORD_RANGE_RE.finditer(text):
        if not is_free(m.start(), m.end()):
            continue
        ph, lo, hi, unit = m.groups()
        matches.append(
            (
                m.start(),
                m.end(),
                m.group(0),
                {"type": "range", "min": _to_float(lo), "max": _to_float(hi), "unit": unit or ("pH" if ph else None)},
            )
        )
        claimed.append((m.start(), m.end()))

    for m in SCALAR_RE.finditer(text):
        if not is_free(m.start(), m.end()):
            continue
        ph, value, unit = m.groups()
        matches.append(
            (m.start(), m.end(), m.group(0), {"type": "scalar", "value": _to_float(value), "unit": unit or ("pH" if ph else None)})
        )
        claimed.append((m.start(), m.end()))

    matches.sort(key=lambda item: item[0])
    return [
        NumberCandidate(index=i, raw=raw, start=start, end=end, parsed=parsed)
        for i, (start, end, raw, parsed) in enumerate(matches)
    ]
