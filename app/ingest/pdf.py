import hashlib

import fitz  # PyMuPDF


def sha256_file(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def extract_text(page: fitz.Page) -> str:
    return page.get_text("text")


def extract_layout(page: fitz.Page) -> dict:
    """Bloki/linie/spany z bbox i fontem - wejście dla heurystyki struktury (M4)."""
    return page.get_text("dict")


def render_png(page: fitz.Page, target_width_px: int = 1600) -> bytes:
    width_pt = page.rect.width or 1.0
    zoom = min(target_width_px / width_pt, 3.0)
    pixmap = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom))
    return pixmap.tobytes("png")
