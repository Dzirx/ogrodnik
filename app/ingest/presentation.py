"""Selektywna regula dla prezentacji (architektura, sekcja 11): tylko slajdy
z niepustym natywnym tekstem staja sie source_visual_assets, formalnie
powiazane z blokiem tekstu tego slajdu. Zwykle fotografie bez tekstu sa
pomijane - nie tworzymy dla nich zadnych rekordow.
"""

from app.db.base import SessionLocal
from app.db.models import (
    DocumentSection,
    SourceBlock,
    SourcePage,
    SourceVersion,
    SourceVisualAsset,
)
from app.ingest.structure import clear_existing_structure


def build_presentation_structure(source_version_id: int) -> None:
    db = SessionLocal()
    try:
        clear_existing_structure(db, source_version_id)
        db.query(SourceVisualAsset).filter_by(source_version_id=source_version_id).delete(
            synchronize_session=False
        )
        db.commit()

        version = db.get(SourceVersion, source_version_id)
        source = version.source
        pages = (
            db.query(SourcePage)
            .filter_by(source_version_id=version.id)
            .order_by(SourcePage.page_index)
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

        for page in pages:
            text = page.extracted_text.strip()
            if not text:
                continue  # slajd bez napisow - pomijany, brak OCR w Etapie A

            visual_asset = SourceVisualAsset(
                source_version_id=version.id,
                page_id=page.id,
                source_slide_no=page.page_index,
                visual_type="slide_caption",
                caption_text=text,
                extracted_text=text,
                locator_json={"page_index": page.page_index, "label": f"slajd {page.page_index}"},
                review_status="candidate",
            )
            db.add(visual_asset)
            db.flush()

            db.add(
                SourceBlock(
                    page_id=page.id,
                    section_id=section.id,
                    sequence_no=page.page_index,
                    block_type="paragraph",
                    text=text,
                    heading_path_json=section.path_json,
                    visual_asset_id=visual_asset.id,
                )
            )

        db.commit()
    finally:
        db.close()
