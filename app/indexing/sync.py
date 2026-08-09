"""Idempotentna synchronizacja source_blocks -> Qdrant (architektura, sekcja
5.1 i 8/Etap 3). Upsert po content_hash: ponowna synchronizacja tej samej
tresci nie tworzy duplikatu i nie wywoluje ponownie embeddingu. Blad Qdrant
nie jest cichy - vector_index_entries.status='error' i wyjatek propaguje
sie do RQ (zadanie konczy sie failed), bez fallbacku na PostgreSQL.
"""

import hashlib
from datetime import datetime

from qdrant_client.models import PointStruct

from app.config import settings
from app.db.base import SessionLocal
from app.db.models import DocumentSection, SourceBlock, SourceVersion, VectorIndexEntry
from app.indexing.embeddings import embed_texts
from app.indexing.qdrant_client import ensure_collection, get_client

BATCH_SIZE = 200


def sync_source_version(source_version_id: int) -> None:
    db = SessionLocal()
    try:
        ensure_collection()

        version = db.get(SourceVersion, source_version_id)
        if version is None:
            raise ValueError(f"source_version {source_version_id} nie istnieje")
        source = version.source

        blocks = (
            db.query(SourceBlock)
            .join(DocumentSection, DocumentSection.id == SourceBlock.section_id)
            .filter(DocumentSection.source_version_id == source_version_id)
            .order_by(SourceBlock.id)
            .all()
        )
        if not blocks:
            return

        existing_by_block_id = {
            entry.source_block_id: entry
            for entry in db.query(VectorIndexEntry).filter(
                VectorIndexEntry.source_block_id.in_([b.id for b in blocks])
            )
        }

        pending = []
        for block in blocks:
            text = _retrieval_text(block, source)
            content_hash = hashlib.sha256(text.encode("utf-8")).hexdigest()
            entry = existing_by_block_id.get(block.id)
            if entry is not None and entry.content_hash == content_hash and entry.status == "ok":
                continue
            pending.append((block, text, content_hash))

        for i in range(0, len(pending), BATCH_SIZE):
            _sync_batch(db, source_version_id, pending[i : i + BATCH_SIZE])
    finally:
        db.close()


def _retrieval_text(block: SourceBlock, source) -> str:
    heading_path = " > ".join(block.section.path_json) if block.section else ""
    return "\n".join(
        part for part in (heading_path, block.text, f"{source.title} ({source.source_role})") if part
    )


def _sync_batch(db, source_version_id: int, batch: list[tuple[SourceBlock, str, str]]) -> None:
    vectors = embed_texts([text for _, text, _ in batch])

    points = [
        PointStruct(
            id=block.id,
            vector=vector,
            payload={
                "source_block_id": block.id,
                "source_version_id": source_version_id,
                "page_index": block.page.page_index if block.page_id else None,
                "section_id": block.section_id,
                "heading_path": block.section.path_json if block.section else [],
                "table_id": block.table_id,
            },
        )
        for (block, _, _), vector in zip(batch, vectors)
    ]

    try:
        get_client().upsert(collection_name=settings.qdrant_collection, points=points)
    except Exception:
        for block, _, content_hash in batch:
            _upsert_entry(db, block.id, source_version_id, content_hash, status="error")
        db.commit()
        raise

    now = datetime.utcnow()
    for block, _, content_hash in batch:
        _upsert_entry(db, block.id, source_version_id, content_hash, status="ok", indexed_at=now)
    db.commit()


def _upsert_entry(
    db, source_block_id: int, source_version_id: int, content_hash: str, status: str, indexed_at=None
) -> None:
    entry = db.query(VectorIndexEntry).filter_by(source_block_id=source_block_id).one_or_none()
    if entry is None:
        entry = VectorIndexEntry(source_block_id=source_block_id, source_version_id=source_version_id)
        db.add(entry)
    entry.qdrant_point_id = str(source_block_id)
    entry.embedding_model = settings.embedding_model
    entry.content_hash = content_hash
    entry.status = status
    entry.indexed_at = indexed_at or datetime.utcnow()
