from app.ingest.structure import (
    CONFIDENCE_THRESHOLD,
    _classify_headings,
    _detect_body_size,
    _heading_confidence,
    _looks_like_table_page,
)


def _block(text, size, bold=False, kind="text"):
    return {"text": text, "kind": kind, "size": size, "bold": bold, "word_count": len(text.split())}


def test_detect_body_size_picks_most_common_size():
    page_blocks = [
        (None, [_block("naglowek", 16.0), _block("dlugi akapit tekstu " * 10, 11.0)]),
        (None, [_block("kolejny akapit tekstu " * 10, 11.0)]),
    ]
    assert _detect_body_size(page_blocks) == 11.0


def test_large_font_is_high_confidence_heading():
    score = _heading_confidence(size_ratio=1.5, bold=True, word_count=3, triggered_by_size=True)
    assert score >= CONFIDENCE_THRESHOLD


def test_bold_only_without_size_increase_is_always_needs_review():
    score = _heading_confidence(size_ratio=1.0, bold=True, word_count=3, triggered_by_size=False)
    assert score < CONFIDENCE_THRESHOLD


def test_classify_headings_ranks_larger_size_as_level_one():
    body_size = 11.0
    page_blocks = [
        (
            None,
            [
                _block("ROZDZIAL PIERWSZY", 18.0, bold=True),
                _block("Podrozdzial", 14.0, bold=True),
                _block("Zwykly tekst akapitu bez niczego specjalnego.", 11.0),
            ],
        )
    ]
    headings = _classify_headings(page_blocks, body_size)
    assert len(headings) == 2
    ranks = {info["size"]: info["rank"] for info in headings.values()}
    assert ranks[18.0] == 1
    assert ranks[14.0] == 2


def test_normal_body_text_is_not_classified_as_heading():
    body_size = 11.0
    page_blocks = [
        (None, [_block("To jest zwykle, dlugie zdanie akapitu opisowego.", 11.0)])
    ]
    headings = _classify_headings(page_blocks, body_size)
    assert headings == {}


def test_looks_like_table_page_detects_multiple_columns():
    # trzy kolumny x co najmniej 3 linie kazda
    x0s = [10, 10, 10, 200, 200, 200, 400, 400, 400]
    assert _looks_like_table_page(x0s) is True


def test_looks_like_table_page_false_for_single_column_text():
    x0s = [10, 10, 10, 10, 10, 10]
    assert _looks_like_table_page(x0s) is False


def test_looks_like_table_page_false_for_empty_page():
    assert _looks_like_table_page([]) is False
