"""Etap 5 walidacja deterministyczna (architektura, sekcja 8) - wykonywana
PRZED zapisem source_statements/facts. Zadny wpis nie przechodzacy tych
testow nie trafia do generowania (kryterium akceptacji #12); dostaje
status=pending_review.
"""

import re

from app.extraction.numbers import NumberCandidate

# Rozne zapisy tej samej jednostki (nie konwersja - to zakazane w MVP bez
# wiedzy ze zrodla, tylko rozpoznanie ze "°C" i "degC" to ten sam znak).
_UNIT_EQUIVALENTS = {"°C": "degc", "degC": "degc"}


def normalize_unit(unit: str | None) -> str | None:
    if unit is None:
        return None
    return _UNIT_EQUIVALENTS.get(unit, unit.lower())


def find_quote_offsets(quote: str, text: str) -> tuple[int, int] | None:
    """Szuka cytatu w tekscie tolerujac roznice w bialych znakach - w tym
    zlamanie wiersza w PDF W SRODKU liczby/zakresu (np. "5,5-\n6,5"), nie
    tylko miedzy slowami. Dopuszcza opcjonalny biały znak pomiedzy kazdym
    znakiem cytatu. Zwraca (start, end) w oryginalnym `text` albo None."""
    chars = [c for c in quote if not c.isspace()]
    if not chars:
        return None
    pattern = r"\s*".join(re.escape(c) for c in chars)
    match = re.search(pattern, text)
    return (match.start(), match.end()) if match else None


def validate_statement(
    statement: dict,
    number_candidates: list[NumberCandidate],
    concept,
    current_text: str,
) -> tuple[bool, str | None, tuple[int, int] | None]:
    """Zwraca (ok, review_reason, quote_offsets_w_current_text).

    Cytat NIE blokuje zatwierdzenia, gdy statement wskazuje na liczbe
    (number_candidate_index) - liczba+jednostka sa juz sprawdzane
    deterministycznie (number_candidates pochodzi z regexu na tekscie
    bloku, niezaleznie od AI), a to jest ostatnia linia obrony przed
    zla liczba w materiale, nie zgodnosc calego cytatu (podatna na
    artefakty PDF/parafraze AI, patrz docs/plans). Dla faktow BEZ liczby
    (value_text, np. "podloze"=ziemia ogrodowa) nie istnieje analogiczne
    sprawdzenie - dla nich cytat zostaje jedyna linia obrony, bez zmian.
    """
    offsets = find_quote_offsets(statement["evidence_quote"], current_text)

    idx = statement.get("number_candidate_index")
    if idx is None:
        if offsets is None:
            return False, "evidence_quote nie jest cytatem z biezacego bloku", None
        return True, None, offsets

    matching = next((c for c in number_candidates if c.index == idx), None)
    if matching is None:
        return False, f"number_candidate_index={idx} nie istnieje na liscie kandydatow", offsets

    if concept is not None and concept.canonical_unit is not None:
        candidate_unit = matching.parsed.get("unit")
        if normalize_unit(candidate_unit) != normalize_unit(concept.canonical_unit):
            return (
                False,
                f"jednostka kandydata '{candidate_unit}' != jednostka koncepcji '{concept.canonical_unit}'",
                offsets,
            )

    return True, None, offsets
