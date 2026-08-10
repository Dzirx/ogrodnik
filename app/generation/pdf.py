"""Etap C: HTML (app/generation/render.py) -> PDF -> MinIO (architektura
§9.4). Weasyprint drukuje juz wyrenderowany, zaudytowany HTML - nie generuje
tresci, tylko uklad strony."""

from weasyprint import HTML

from app.ingest.storage import ensure_bucket, upload_bytes


def render_pdf_bytes(html: str) -> bytes:
    return HTML(string=html).write_pdf()


def store_document_pdf(document_version_id: int, pdf_bytes: bytes) -> str:
    object_key = f"documents/{document_version_id}/generated.pdf"
    ensure_bucket()
    upload_bytes(object_key, pdf_bytes, content_type="application/pdf")
    return object_key
