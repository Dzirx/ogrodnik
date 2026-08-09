"""Efemeryczny context_bundle dla LLM (architektura sekcje 6.5/9.2).

Nie persystujemy go jako tabele w Etapie B - trwaly `context_bundles` to
Etap C (§15). Audytowalnosc w Etapie B zapewnia `evidence` + walidacja
deterministyczna, nie kopia kontekstu.
"""

from app.db.models import SourceBlock, SourceVisualAsset


def build_context_bundle(db, block: SourceBlock) -> dict:
    section = block.section
    heading_path = section.path_json if section else []

    previous_block = None
    next_block = None
    if section is not None:
        previous_block = (
            db.query(SourceBlock)
            .filter(SourceBlock.section_id == section.id, SourceBlock.sequence_no < block.sequence_no)
            .order_by(SourceBlock.sequence_no.desc())
            .first()
        )
        next_block = (
            db.query(SourceBlock)
            .filter(SourceBlock.section_id == section.id, SourceBlock.sequence_no > block.sequence_no)
            .order_by(SourceBlock.sequence_no.asc())
            .first()
        )

    related_visual_caption = None
    if block.visual_asset_id:
        visual = db.get(SourceVisualAsset, block.visual_asset_id)
        if visual is not None:
            related_visual_caption = visual.caption_text

    return {
        "heading_path": heading_path,
        "current_text": block.text,
        "previous_text": previous_block.text if previous_block else None,
        "next_text": next_block.text if next_block else None,
        "related_visual_caption": related_visual_caption,
    }
