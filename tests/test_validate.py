from types import SimpleNamespace

from app.extraction.numbers import NumberCandidate
from app.extraction.validate import find_quote_offsets, validate_statement


def _concept(canonical_unit=None):
    return SimpleNamespace(canonical_unit=canonical_unit)


def test_find_quote_offsets_exact_match():
    text = "Temperatura wynosi 22-28 stopni."
    offsets = find_quote_offsets("Temperatura wynosi", text)
    assert text[offsets[0] : offsets[1]] == "Temperatura wynosi"


def test_find_quote_offsets_tolerates_line_break_between_words():
    text = "pH 5,5–\n6,5 w torfie."
    offsets = find_quote_offsets("pH 5,5–6,5 w torfie", text)
    assert offsets is not None


def test_find_quote_offsets_returns_none_when_not_present():
    assert find_quote_offsets("cos czego tu nie ma", "zupelnie inny tekst") is None


def test_find_quote_offsets_empty_quote_returns_none():
    assert find_quote_offsets("", "jakis tekst") is None


def test_validate_statement_accepts_quote_not_in_block_when_no_number():
    """Decyzja produktowa (2026-08-13): kontrola redaktora zostaje wylacznie
    dla liczb - fakt bez liczby (value_text) juz nie jest blokowany
    niezgodnoscia cytatu (patrz docs/plans)."""
    statement = {"evidence_quote": "wymyslony cytat", "number_candidate_index": None}
    ok, reason, offsets = validate_statement(statement, [], None, "zupelnie inny tekst blogu")
    assert ok is True
    assert reason is None
    assert offsets is None


def test_validate_statement_rejects_unknown_candidate_index():
    statement = {"evidence_quote": "temperatura 22°C", "number_candidate_index": 5}
    ok, reason, offsets = validate_statement(statement, [], None, "temperatura 22°C")
    assert ok is False
    assert "number_candidate_index" in reason


def test_validate_statement_accepts_matching_unit():
    candidates = [NumberCandidate(index=0, raw="22°C", start=0, end=4, parsed={"type": "scalar", "value": 22.0, "unit": "°C"})]
    statement = {"evidence_quote": "22°C", "number_candidate_index": 0}
    ok, reason, offsets = validate_statement(statement, candidates, _concept("degC"), "22°C")
    assert ok is True
    assert reason is None


def test_validate_statement_treats_degree_symbol_and_degc_as_same_unit():
    """Regresja: '°C' i 'degC' to ten sam znak zapisany inaczej - walidator
    fałszywie odrzucał to jako niezgodność jednostek przed poprawka."""
    candidates = [NumberCandidate(index=0, raw="25°C", start=0, end=4, parsed={"type": "scalar", "value": 25.0, "unit": "°C"})]
    statement = {"evidence_quote": "25°C", "number_candidate_index": 0}
    ok, reason, offsets = validate_statement(statement, candidates, _concept("degC"), "25°C")
    assert ok is True, reason


def test_validate_statement_rejects_genuinely_different_unit():
    candidates = [NumberCandidate(index=0, raw="2-3mm", start=0, end=5, parsed={"type": "range", "min": 2.0, "max": 3.0, "unit": "mm"})]
    statement = {"evidence_quote": "2-3mm", "number_candidate_index": 0}
    ok, reason, offsets = validate_statement(statement, candidates, _concept("degC"), "2-3mm")
    assert ok is False
    assert "jednostka" in reason


def test_validate_statement_without_number_candidate_is_always_accepted():
    statement = {"evidence_quote": "opinia bez liczby", "number_candidate_index": None}
    ok, reason, offsets = validate_statement(statement, [], None, "to jest opinia bez liczby w tekscie")
    assert ok is True
    assert offsets is not None  # cytat sie znalazl, ale i tak nie blokowalby gdyby nie


def test_validate_statement_accepts_number_match_even_when_quote_mismatches():
    """Cytat sie nie zgadza z blokiem (np. artefakt PDF/parafraza AI), ale
    liczba+jednostka sa deterministycznie zweryfikowane - to ma wystarczyc,
    cytat nie blokuje. Patrz docs/plans."""
    candidates = [NumberCandidate(index=0, raw="22-28", start=0, end=5, parsed={"type": "range", "min": 22.0, "max": 28.0, "unit": "degC"})]
    statement = {"evidence_quote": "cytat ktory nie zgadza sie z blokiem", "number_candidate_index": 0}
    ok, reason, offsets = validate_statement(statement, candidates, _concept("degC"), "zupelnie inny tekst bloku z 22-28 gdzies w srodku")
    assert ok is True
    assert reason is None


def test_validate_statement_rejects_bad_number_even_when_quote_also_mismatches():
    """Relaksacja cytatu nie idzie za daleko - jesli liczba/jednostka
    faktycznie sie nie zgadza, statement i tak idzie do kolejki."""
    candidates = [NumberCandidate(index=0, raw="2-3mm", start=0, end=5, parsed={"type": "range", "min": 2.0, "max": 3.0, "unit": "mm"})]
    statement = {"evidence_quote": "cytat ktory nie zgadza sie z blokiem", "number_candidate_index": 0}
    ok, reason, offsets = validate_statement(statement, candidates, _concept("degC"), "zupelnie inny tekst bloku")
    assert ok is False
    assert "jednostka" in reason
