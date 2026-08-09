import pytest

from app.db.base import SessionLocal
from app.db.models import DocumentSection, Source, SourceBlock, SourceVersion, Workspace
from app.extraction.context import build_context_bundle


@pytest.fixture
def three_blocks_in_a_section():
    db = SessionLocal()
    workspace = Workspace(name="pytest-tmp-context")
    db.add(workspace)
    db.commit()

    source = Source(
        workspace_id=workspace.id, kind="pdf_book", title="Test", source_role="poradnik", rights_status="confirmed"
    )
    db.add(source)
    db.commit()

    version = SourceVersion(source_id=source.id, sha256="abc", object_key="unused")
    db.add(version)
    db.commit()

    section = DocumentSection(
        source_version_id=version.id,
        parent_section_id=None,
        title="Nawożenie",
        level=1,
        path_json=["Pomidor", "Nawożenie"],
        sequence_no=0,
        structure_confidence=1.0,
        review_status="ok",
    )
    db.add(section)
    db.commit()

    blocks = [
        SourceBlock(
            section_id=section.id,
            sequence_no=i,
            block_type="paragraph",
            text=text,
            heading_path_json=section.path_json,
        )
        for i, text in enumerate(["Pierwszy akapit.", "Drugi akapit.", "Trzeci akapit."])
    ]
    db.add_all(blocks)
    db.commit()
    block_ids = [b.id for b in blocks]

    yield db, block_ids

    db.query(SourceBlock).filter_by(section_id=section.id).delete()
    db.query(DocumentSection).filter_by(id=section.id).delete()
    db.query(SourceVersion).filter_by(id=version.id).delete()
    db.query(Source).filter_by(id=source.id).delete()
    db.query(Workspace).filter_by(id=workspace.id).delete()
    db.commit()
    db.close()


def test_middle_block_has_both_neighbors(three_blocks_in_a_section):
    db, block_ids = three_blocks_in_a_section
    middle = db.get(SourceBlock, block_ids[1])
    bundle = build_context_bundle(db, middle)
    assert bundle["current_text"] == "Drugi akapit."
    assert bundle["previous_text"] == "Pierwszy akapit."
    assert bundle["next_text"] == "Trzeci akapit."
    assert bundle["heading_path"] == ["Pomidor", "Nawożenie"]


def test_first_block_has_no_previous(three_blocks_in_a_section):
    db, block_ids = three_blocks_in_a_section
    first = db.get(SourceBlock, block_ids[0])
    bundle = build_context_bundle(db, first)
    assert bundle["previous_text"] is None
    assert bundle["next_text"] == "Drugi akapit."


def test_last_block_has_no_next(three_blocks_in_a_section):
    db, block_ids = three_blocks_in_a_section
    last = db.get(SourceBlock, block_ids[2])
    bundle = build_context_bundle(db, last)
    assert bundle["next_text"] is None
    assert bundle["previous_text"] == "Drugi akapit."


def test_block_without_section_returns_empty_heading_path_and_no_neighbors():
    db = SessionLocal()
    workspace = Workspace(name="pytest-tmp-context-orphan")
    db.add(workspace)
    db.commit()
    source = Source(
        workspace_id=workspace.id, kind="transcript", title="Test", source_role="praktyka_prowadzacego", rights_status="confirmed"
    )
    db.add(source)
    db.commit()
    version = SourceVersion(source_id=source.id, sha256="def", object_key="unused")
    db.add(version)
    db.commit()
    orphan_block = SourceBlock(
        section_id=None, sequence_no=0, block_type="paragraph", text="Bez sekcji.", heading_path_json=[]
    )
    db.add(orphan_block)
    db.commit()

    bundle = build_context_bundle(db, orphan_block)
    assert bundle["heading_path"] == []
    assert bundle["previous_text"] is None
    assert bundle["next_text"] is None

    db.query(SourceBlock).filter_by(id=orphan_block.id).delete()
    db.query(SourceVersion).filter_by(id=version.id).delete()
    db.query(Source).filter_by(id=source.id).delete()
    db.query(Workspace).filter_by(id=workspace.id).delete()
    db.commit()
    db.close()
