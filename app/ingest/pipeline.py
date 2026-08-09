import fitz

from app.db.base import SessionLocal
from app.db.models import SourcePage, SourceTranscriptSegment, SourceVersion
from app.indexing.sync import sync_source_version
from app.ingest import pdf as pdf_ingest
from app.ingest import presentation as presentation_ingest
from app.ingest import srt as srt_ingest
from app.ingest import structure as structure_ingest
from app.ingest.storage import download_bytes, ensure_bucket, upload_bytes


def ingest_source_version(source_version_id: int) -> None:
    db = SessionLocal()
    try:
        version = db.get(SourceVersion, source_version_id)
        if version is None:
            raise ValueError(f"source_version {source_version_id} nie istnieje")

        version.extraction_status = "in_progress"
        db.commit()

        source = version.source
        original_bytes = download_bytes(version.object_key)

        if source.kind == "transcript":
            _ingest_transcript(db, version, original_bytes)
        else:
            _ingest_pdf(db, version, source, original_bytes)
        db.commit()

        build_structure(source_version_id)
        sync_source_version(source_version_id)

        version = db.get(SourceVersion, source_version_id)
        version.extraction_status = "done"
        db.commit()
    except Exception:
        db.rollback()
        version = db.get(SourceVersion, source_version_id)
        if version is not None:
            version.extraction_status = "error"
            db.commit()
        raise
    finally:
        db.close()


def build_structure(source_version_id: int) -> None:
    db = SessionLocal()
    try:
        version = db.get(SourceVersion, source_version_id)
        kind = version.source.kind
    finally:
        db.close()

    if kind == "transcript":
        structure_ingest.build_transcript_structure(source_version_id)
    elif kind == "pdf_presentation":
        presentation_ingest.build_presentation_structure(source_version_id)
    else:
        structure_ingest.build_pdf_structure(source_version_id)


def _ingest_transcript(db, version: SourceVersion, original_bytes: bytes) -> None:
    text = original_bytes.decode("utf-8")
    for seg in srt_ingest.parse_srt(text):
        db.add(
            SourceTranscriptSegment(
                source_version_id=version.id,
                sequence_no=seg.sequence_no,
                timestamp_start=seg.timestamp_start,
                timestamp_end=seg.timestamp_end,
                text=seg.text,
                extraction_method="srt",
            )
        )
    db.commit()


def _ingest_pdf(db, version: SourceVersion, source, original_bytes: bytes) -> None:
    ensure_bucket()
    doc = fitz.open(stream=original_bytes, filetype="pdf")
    for i, page in enumerate(doc, start=1):
        text = pdf_ingest.extract_text(page)
        png_bytes = pdf_ingest.render_png(page)
        object_key = f"sources/{source.id}/v{version.id}/pages/{i:04d}.png"
        upload_bytes(object_key, png_bytes, content_type="image/png")
        db.add(
            SourcePage(
                source_version_id=version.id,
                page_index=i,
                rendered_object_key=object_key,
                extracted_text=text,
                extraction_method="pdf_text_layer",
            )
        )
    db.commit()
