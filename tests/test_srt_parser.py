from app.ingest.srt import parse_srt

SAMPLE = """1
00:00:05,780 --> 00:00:09,220
Pomidory w uprawie ekologicznej,

2
00:00:09,220 --> 00:00:12,460
jak Państwo się już zorientowali,

3
00:00:12,460 --> 00:00:15,140
to nie jest
taki całkiem prosty temat,
"""


def test_parses_all_segments_in_order():
    segments = parse_srt(SAMPLE)
    assert [s.sequence_no for s in segments] == [1, 2, 3]


def test_preserves_exact_timestamps_from_file():
    segments = parse_srt(SAMPLE)
    assert segments[0].timestamp_start == "00:00:05,780"
    assert segments[0].timestamp_end == "00:00:09,220"
    assert segments[2].timestamp_end == "00:00:15,140"


def test_joins_multiline_text_into_single_line():
    segments = parse_srt(SAMPLE)
    assert segments[2].text == "to nie jest taki całkiem prosty temat,"


def test_empty_content_returns_no_segments():
    assert parse_srt("") == []


def test_handles_crlf_line_endings():
    crlf_sample = SAMPLE.replace("\n", "\r\n")
    segments = parse_srt(crlf_sample)
    assert len(segments) == 3
    assert segments[0].timestamp_start == "00:00:05,780"


def test_sequence_no_ignores_gaps_in_source_numbering():
    sample_with_gap = SAMPLE.replace("2\n00:00:09", "7\n00:00:09")
    segments = parse_srt(sample_with_gap)
    assert [s.sequence_no for s in segments] == [1, 2, 3]
