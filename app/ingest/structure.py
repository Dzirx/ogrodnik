"""Heurystyka budowy document_sections/source_blocks dla PDF-ow ksiazkowych
oraz plaska struktura dla transkrypcji (patrz docs/plans/etap-a-source-ingest.md).

Nagrywanie nie jest ML-owym layout parserem: rozpoznanie naglowka opiera sie
o rozmiar czcionki wzgledem tekstu glownego i pogrubienie+dlugosc linii.
Niska pewnosc tworzy review_task typu structure_review zamiast cichego
zatwierdzenia (kryterium akceptacji #20 architektury).
"""

from collections import Counter

import fitz

from app.db.base import SessionLocal
from app.db.models import (
    DocumentSection,
    ReviewTask,
    SourceBlock,
    SourcePage,
    SourceTranscriptSegment,
    SourceVersion,
)
from app.ingest.storage import download_bytes

BODY_SIZE_RATIO_HEADING = 1.15
MAX_HEADING_WORDS = 12
MAX_HEADING_LEVEL = 6
CONFIDENCE_THRESHOLD = 0.6
BOLD_FLAG = 1 << 4
FALLBACK_SECTION_CONFIDENCE = 0.3


def clear_existing_structure(db, source_version_id: int) -> None:
    """Usuwa dawne document_sections/source_blocks tej wersji przed odbudowa
    (rebuild-structure musi zastapic mape, nie duplikowac jej)."""
    section_ids = [
        row[0]
        for row in db.query(DocumentSection.id).filter_by(source_version_id=source_version_id).all()
    ]
    if section_ids:
        db.query(SourceBlock).filter(SourceBlock.section_id.in_(section_ids)).delete(
            synchronize_session=False
        )
        db.query(ReviewTask).filter(
            ReviewTask.task_type == "structure_review",
            ReviewTask.target_type == "document_section",
            ReviewTask.target_id.in_(section_ids),
        ).delete(synchronize_session=False)
    db.query(DocumentSection).filter_by(source_version_id=source_version_id).delete(
        synchronize_session=False
    )
    db.commit()


def build_pdf_structure(source_version_id: int) -> None:
    db = SessionLocal()
    try:
        clear_existing_structure(db, source_version_id)
        version = db.get(SourceVersion, source_version_id)
        source = version.source
        pages = (
            db.query(SourcePage)
            .filter_by(source_version_id=version.id)
            .order_by(SourcePage.page_index)
            .all()
        )

        original_bytes = download_bytes(version.object_key)
        doc = fitz.open(stream=original_bytes, filetype="pdf")
        page_blocks = _extract_page_blocks(pages, doc)
        body_size = _detect_body_size(page_blocks)
        heading_info = _classify_headings(page_blocks, body_size)

        _build_sections_and_blocks(db, version, source.title, page_blocks, heading_info)
        db.commit()
    finally:
        db.close()


def build_transcript_structure(source_version_id: int) -> None:
    """Plaska struktura: jedna sekcja, kazdy segment = source_block."""
    db = SessionLocal()
    try:
        clear_existing_structure(db, source_version_id)
        version = db.get(SourceVersion, source_version_id)
        source = version.source
        segments = (
            db.query(SourceTranscriptSegment)
            .filter_by(source_version_id=version.id)
            .order_by(SourceTranscriptSegment.sequence_no)
            .all()
        )

        section = DocumentSection(
            source_version_id=version.id,
            parent_section_id=None,
            title=source.title,
            level=1,
            path_json=[source.title],
            sequence_no=0,
            structure_confidence=1.0,
            review_status="ok",
        )
        db.add(section)
        db.flush()

        for seg in segments:
            db.add(
                SourceBlock(
                    section_id=section.id,
                    sequence_no=seg.sequence_no,
                    block_type="transcript_segment",
                    text=seg.text,
                    heading_path_json=section.path_json,
                    transcript_segment_id=seg.id,
                )
            )
        db.commit()
    finally:
        db.close()


def _extract_page_blocks(pages: list[SourcePage], doc: fitz.Document) -> list[tuple[SourcePage, list[dict]]]:
    result = []
    for page_row, page in zip(pages, doc):
        raw = page.get_text("dict")
        blocks = []
        line_x0s = []

        for raw_block in raw.get("blocks", []):
            if raw_block.get("type") != 0:
                continue  # blok obrazu, nie tekstu

            line_texts = []
            sizes = []
            bold_flags = []
            for line in raw_block.get("lines", []):
                spans = line.get("spans", [])
                line_text = "".join(s.get("text", "") for s in spans).strip()
                if line_text:
                    line_texts.append(line_text)
                    line_x0s.append(line.get("bbox", [0])[0])
                for span in spans:
                    if span.get("text", "").strip():
                        sizes.append(span.get("size", 0))
                        bold_flags.append(bool(span.get("flags", 0) & BOLD_FLAG))

            block_text = "\n".join(line_texts).strip()
            if not block_text:
                continue

            avg_size = round((sum(sizes) / len(sizes)) * 2) / 2 if sizes else 0.0
            blocks.append(
                {
                    "text": block_text,
                    "kind": "text",
                    "size": avg_size,
                    "bold": any(bold_flags),
                    "word_count": len(block_text.split()),
                }
            )

        if _looks_like_table_page(line_x0s):
            combined = "\n".join(b["text"] for b in blocks)
            blocks = [{"text": combined, "kind": "table_candidate"}] if combined.strip() else []

        result.append((page_row, blocks))
    return result


def _looks_like_table_page(line_x0s: list[float], min_lines_per_column: int = 3, min_columns: int = 3) -> bool:
    if not line_x0s:
        return False
    buckets = Counter(round(x / 20) * 20 for x in line_x0s)
    strong_columns = sum(1 for count in buckets.values() if count >= min_lines_per_column)
    return strong_columns >= min_columns


def _detect_body_size(page_blocks: list[tuple[SourcePage, list[dict]]]) -> float:
    counter: Counter = Counter()
    for _, blocks in page_blocks:
        for block in blocks:
            if block["kind"] == "text":
                counter[block["size"]] += max(block["word_count"], 1)
    return counter.most_common(1)[0][0] if counter else 10.0


def _classify_headings(page_blocks: list[tuple[SourcePage, list[dict]]], body_size: float) -> dict[int, dict]:
    heading_sizes: set[float] = set()
    candidates: dict[int, dict] = {}

    for _, blocks in page_blocks:
        for block in blocks:
            if block["kind"] != "text":
                continue
            size_ratio = block["size"] / body_size if body_size else 1.0
            triggered_by_size = size_ratio > BODY_SIZE_RATIO_HEADING
            ends_like_sentence = block["text"].rstrip().endswith((".", ","))
            triggered_by_bold_only = (
                not triggered_by_size
                and block["bold"]
                and block["word_count"] <= MAX_HEADING_WORDS
                and not ends_like_sentence
            )
            if triggered_by_size or triggered_by_bold_only:
                heading_sizes.add(block["size"])
                candidates[id(block)] = {
                    "size": block["size"],
                    "size_ratio": size_ratio,
                    "bold": block["bold"],
                    "word_count": block["word_count"],
                    "triggered_by_size": triggered_by_size,
                }

    ranked_sizes = sorted(heading_sizes, reverse=True)
    rank_by_size = {size: min(i + 1, MAX_HEADING_LEVEL) for i, size in enumerate(ranked_sizes)}

    for info in candidates.values():
        info["rank"] = rank_by_size[info["size"]]
        info["confidence"] = _heading_confidence(
            info["size_ratio"], info["bold"], info["word_count"], info["triggered_by_size"]
        )

    return candidates


def _heading_confidence(size_ratio: float, bold: bool, word_count: int, triggered_by_size: bool) -> float:
    if not triggered_by_size:
        # Rozpoznane wylacznie przez pogrubienie, bez wiekszej czcionki - to
        # slaby sygnal (np. wyroznione ostrzezenie prawne w tekscie, nie
        # naglowek). Zawsze needs_review, nigdy cichego zatwierdzenia.
        score = 0.35
        if word_count <= 5:
            score += 0.1
        return score

    score = 0.65
    if size_ratio >= 1.3:
        score += 0.2
    if bold:
        score += 0.1
    if word_count <= 8:
        score += 0.05
    return min(score, 1.0)


def _build_sections_and_blocks(
    db,
    version: SourceVersion,
    source_title: str,
    page_blocks: list[tuple[SourcePage, list[dict]]],
    heading_info: dict[int, dict],
) -> None:
    stack: list[tuple[DocumentSection, int]] = []  # (section, rank_uzyty_do_popowania)
    sibling_counters: dict[int | None, int] = {}
    block_sequence = 0

    def open_section(title: str, rank: int, confidence: float) -> DocumentSection:
        while stack and stack[-1][1] >= rank:
            stack.pop()
        parent = stack[-1][0] if stack else None
        parent_key = parent.id if parent else None
        seq = sibling_counters.get(parent_key, 0)
        sibling_counters[parent_key] = seq + 1
        section = DocumentSection(
            source_version_id=version.id,
            parent_section_id=parent_key,
            title=title[:512],
            level=len(stack) + 1,
            path_json=(parent.path_json if parent else []) + [title[:512]],
            sequence_no=seq,
            structure_confidence=confidence,
            review_status="ok" if confidence >= CONFIDENCE_THRESHOLD else "needs_review",
        )
        db.add(section)
        db.flush()
        if confidence < CONFIDENCE_THRESHOLD:
            db.add(
                ReviewTask(
                    task_type="structure_review",
                    target_type="document_section",
                    target_id=section.id,
                    question_json={
                        "title": section.title,
                        "reason": "niska pewnosc rozpoznania naglowka/struktury",
                        "confidence": confidence,
                    },
                )
            )
        stack.append((section, rank))
        return section

    for page, blocks in page_blocks:
        for block in blocks:
            current_seq = block_sequence
            block_sequence += 1

            if block["kind"] == "table_candidate":
                if not stack:
                    open_section(source_title, rank=1, confidence=FALLBACK_SECTION_CONFIDENCE)
                section = stack[-1][0]
                db.add(
                    SourceBlock(
                        page_id=page.id,
                        section_id=section.id,
                        sequence_no=current_seq,
                        block_type="table_candidate",
                        text=block["text"],
                        heading_path_json=section.path_json,
                    )
                )
                continue

            info = heading_info.get(id(block))
            if info is not None:
                section = open_section(block["text"], info["rank"], info["confidence"])
                db.add(
                    SourceBlock(
                        page_id=page.id,
                        section_id=section.id,
                        sequence_no=current_seq,
                        block_type="heading",
                        text=block["text"],
                        heading_path_json=section.path_json,
                    )
                )
                continue

            if not stack:
                open_section(source_title, rank=1, confidence=FALLBACK_SECTION_CONFIDENCE)
            section = stack[-1][0]
            db.add(
                SourceBlock(
                    page_id=page.id,
                    section_id=section.id,
                    sequence_no=current_seq,
                    block_type="paragraph",
                    text=block["text"],
                    heading_path_json=section.path_json,
                )
            )
