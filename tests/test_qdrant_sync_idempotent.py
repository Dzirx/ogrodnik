"""Testy sync.sync_source_version na prawdziwym Postgresie (docker-compose),
z zamockowanym OpenAI/Qdrant - zeby nie zaleziec od sieci/kredytow w testach.
Wymaga uruchomienia w kontenerze api: `docker compose exec api pytest`.
"""

from unittest.mock import MagicMock

import pytest

from app.db.base import SessionLocal
from app.db.models import (
    DocumentSection,
    Source,
    SourceBlock,
    SourceVersion,
    VectorIndexEntry,
    Workspace,
)
from app.indexing import sync as sync_module


@pytest.fixture
def sample_version():
    db = SessionLocal()
    workspace = Workspace(name="pytest-tmp")
    db.add(workspace)
    db.commit()

    source = Source(
        workspace_id=workspace.id,
        kind="pdf_book",
        title="Test Source",
        source_role="poradnik",
        rights_status="confirmed",
    )
    db.add(source)
    db.commit()

    version = SourceVersion(source_id=source.id, sha256="deadbeef", object_key="unused")
    db.add(version)
    db.commit()

    section = DocumentSection(
        source_version_id=version.id,
        parent_section_id=None,
        title="Sekcja testowa",
        level=1,
        path_json=["Sekcja testowa"],
        sequence_no=0,
        structure_confidence=1.0,
        review_status="ok",
    )
    db.add(section)
    db.commit()

    block = SourceBlock(
        section_id=section.id,
        sequence_no=0,
        block_type="paragraph",
        text="Testowy tekst o pomidorach.",
        heading_path_json=["Sekcja testowa"],
    )
    db.add(block)
    db.commit()

    yield version.id, block.id

    db.query(VectorIndexEntry).filter_by(source_version_id=version.id).delete()
    db.query(SourceBlock).filter_by(section_id=section.id).delete()
    db.query(DocumentSection).filter_by(id=section.id).delete()
    db.query(SourceVersion).filter_by(id=version.id).delete()
    db.query(Source).filter_by(id=source.id).delete()
    db.query(Workspace).filter_by(id=workspace.id).delete()
    db.commit()
    db.close()


def _patch_backends(monkeypatch, embed_result=None, upsert_side_effect=None):
    fake_embed = MagicMock(return_value=embed_result or [[0.1, 0.2, 0.3]])
    fake_client = MagicMock()
    if upsert_side_effect is not None:
        fake_client.upsert.side_effect = upsert_side_effect
    monkeypatch.setattr(sync_module, "embed_texts", fake_embed)
    monkeypatch.setattr(sync_module, "get_client", lambda: fake_client)
    monkeypatch.setattr(sync_module, "ensure_collection", lambda: None)
    return fake_embed, fake_client


def test_sync_creates_ok_vector_index_entry(sample_version, monkeypatch):
    version_id, block_id = sample_version
    fake_embed, fake_client = _patch_backends(monkeypatch)

    sync_module.sync_source_version(version_id)

    assert fake_embed.call_count == 1
    assert fake_client.upsert.call_count == 1

    db = SessionLocal()
    entry = db.query(VectorIndexEntry).filter_by(source_block_id=block_id).one()
    assert entry.status == "ok"
    db.close()


def test_second_sync_with_unchanged_content_skips_embedding(sample_version, monkeypatch):
    version_id, _ = sample_version
    fake_embed, fake_client = _patch_backends(monkeypatch)

    sync_module.sync_source_version(version_id)
    sync_module.sync_source_version(version_id)

    assert fake_embed.call_count == 1
    assert fake_client.upsert.call_count == 1


def test_qdrant_failure_sets_error_status_and_raises(sample_version, monkeypatch):
    version_id, block_id = sample_version
    _patch_backends(monkeypatch, upsert_side_effect=RuntimeError("qdrant down"))

    with pytest.raises(RuntimeError):
        sync_module.sync_source_version(version_id)

    db = SessionLocal()
    entry = db.query(VectorIndexEntry).filter_by(source_block_id=block_id).one()
    assert entry.status == "error"
    db.close()
