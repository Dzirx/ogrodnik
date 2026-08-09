import hashlib

import fitz

from app.ingest.pdf import extract_text, render_png, sha256_file


def _make_pdf_bytes(text: str) -> bytes:
    doc = fitz.open()
    page = doc.new_page(width=500, height=700)
    page.insert_text((72, 72), text, fontsize=12)
    return doc.tobytes()


def test_extract_text_returns_inserted_text():
    doc = fitz.open(stream=_make_pdf_bytes("Testowy akapit o pomidorach"), filetype="pdf")
    text = extract_text(doc[0])
    assert "pomidorach" in text


def test_render_png_produces_valid_png_capped_at_target_width():
    doc = fitz.open(stream=_make_pdf_bytes("Test"), filetype="pdf")
    png_bytes = render_png(doc[0], target_width_px=800)
    assert png_bytes[:8] == b"\x89PNG\r\n\x1a\n"

    pixmap = fitz.Pixmap(png_bytes)
    assert pixmap.width == 800


def test_sha256_file_matches_hashlib_reference(tmp_path):
    file_path = tmp_path / "sample.txt"
    content = b"pomidor"
    file_path.write_bytes(content)

    expected = hashlib.sha256(content).hexdigest()
    assert sha256_file(str(file_path)) == expected
