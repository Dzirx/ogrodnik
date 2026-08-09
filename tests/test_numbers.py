from app.extraction.numbers import find_number_candidates


def test_range_with_degrees_no_space():
    candidates = find_number_candidates("Dla kiełkowania stosuje się zakres 22–28°C.")
    assert len(candidates) == 1
    c = candidates[0]
    assert c.parsed == {"type": "range", "min": 22.0, "max": 28.0, "unit": "°C"}
    assert c.raw == "22–28°C"


def test_range_with_decimal_comma_and_ph_prefix():
    candidates = find_number_candidates("Optymalny odczyn to pH 6,0-6,5 w torfie.")
    assert len(candidates) == 1
    assert candidates[0].parsed == {"type": "range", "min": 6.0, "max": 6.5, "unit": "pH"}


def test_range_with_cm_unit_and_ascii_hyphen():
    candidates = find_number_candidates("Odstęp między rzędami 40-60 cm.")
    assert candidates[0].parsed == {"type": "range", "min": 40.0, "max": 60.0, "unit": "cm"}


def test_ratio_spacing_pattern():
    candidates = find_number_candidates("Rozstawa sadzenia to 80x40 cm.")
    assert len(candidates) == 1
    assert candidates[0].parsed == {"type": "ratio", "left": 80.0, "right": 40.0, "unit": "cm"}


def test_scalar_with_unit():
    candidates = find_number_candidates("Temperatura wynosi 18°C przez noc.")
    assert candidates[0].parsed == {"type": "scalar", "value": 18.0, "unit": "°C"}


def test_scalar_without_unit():
    candidates = find_number_candidates("Zaobserwowano 3 przypadki choroby.")
    assert candidates[0].parsed == {"type": "scalar", "value": 3.0, "unit": None}


def test_range_endpoints_are_not_also_returned_as_separate_scalars():
    candidates = find_number_candidates("zakres 22-28°C")
    assert len(candidates) == 1  # nie 22, 28°C osobno


def test_unit_letter_does_not_swallow_following_word():
    candidates = find_number_candidates("Siew planowany jest na 15 marca.")
    assert candidates[0].parsed == {"type": "scalar", "value": 15.0, "unit": None}


def test_index_follows_reading_order():
    candidates = find_number_candidates("Najpierw 10 cm, potem zakres 20-30°C.")
    assert [c.index for c in candidates] == [0, 1]
    assert candidates[0].parsed["value"] == 10.0
    assert candidates[1].parsed["min"] == 20.0


def test_start_end_positions_match_raw_in_text():
    text = "Odstęp między rzędami 40-60 cm w gruncie."
    candidates = find_number_candidates(text)
    c = candidates[0]
    assert text[c.start : c.end] == c.raw


def test_no_numbers_returns_empty_list():
    assert find_number_candidates("Zwykly tekst bez liczb.") == []


def test_mm_is_not_truncated_to_m():
    candidates = find_number_candidates("Grubosc folii to 5mm.")
    assert candidates[0].parsed == {"type": "scalar", "value": 5.0, "unit": "mm"}


def test_percent_unit_before_whitespace():
    candidates = find_number_candidates("Wilgotnosc gleby powinna wynosic 50% pojemnosci wodnej.")
    assert candidates[0].parsed == {"type": "scalar", "value": 50.0, "unit": "%"}


def test_word_range_od_do_is_recognized_as_single_range_not_two_scalars():
    """Regresja: 'wartosc pH od 5,5 do 5,8' bylo wczesniej lapane jako dwa
    osobne skalary (5,5 i 5,8), co LLM zapisywal jako dwa rozne fakty
    zamiast jednego zakresu."""
    candidates = find_number_candidates("wartość pH od 5,5 do 5,8")
    assert len(candidates) == 1
    assert candidates[0].parsed == {"type": "range", "min": 5.5, "max": 5.8, "unit": "pH"}


def test_word_range_with_known_suffix_unit():
    candidates = find_number_candidates("odstep od 40 do 60 cm")
    assert len(candidates) == 1
    assert candidates[0].parsed == {"type": "range", "min": 40.0, "max": 60.0, "unit": "cm"}
