import re
from dataclasses import dataclass

_BLOCK_RE = re.compile(
    r"\d+\s*\n"
    r"(\d{2}:\d{2}:\d{2},\d{3})\s*-->\s*(\d{2}:\d{2}:\d{2},\d{3})\s*\n"
    r"(.*?)(?=\n\s*\n\d+\s*\n|\Z)",
    re.S,
)


@dataclass
class TranscriptSegment:
    sequence_no: int
    timestamp_start: str
    timestamp_end: str
    text: str


def parse_srt(content: str) -> list[TranscriptSegment]:
    """Parsuje SRT zachowując dokładne znaczniki czasu z pliku.

    sequence_no jest kolejnością wystąpienia w pliku (nie numerem blokowym
    SRT), żeby ewentualne dziury w numeracji źródłowej nie psuły kolejności.
    """
    normalized = content.replace("\r\n", "\n").strip() + "\n\n"
    segments = []
    for i, match in enumerate(_BLOCK_RE.finditer(normalized), start=1):
        start, end, raw_text = match.groups()
        text = " ".join(line.strip() for line in raw_text.strip().splitlines() if line.strip())
        segments.append(
            TranscriptSegment(sequence_no=i, timestamp_start=start, timestamp_end=end, text=text)
        )
    return segments
