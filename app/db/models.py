"""Modele Etapu A (rejestracja źródeł, strony/struktura, Qdrant).

Statusy są prostymi kolumnami tekstowymi (bez SQLAlchemy Enum), żeby migracje
nie musiały zarządzać typami enum w Postgresie. Dopuszczalne wartości są
udokumentowane przy każdej kolumnie i pilnowane w kodzie aplikacji, nie w
bazie - zgodnie z architektura-mvp-v3, Etap A nie wprowadza jeszcze
facts/structured_records/decisions, więc słownik statusów faktów z §6.3 nie
ma tu zastosowania.
"""

from datetime import date, datetime

from sqlalchemy import (
    Date,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base


class Workspace(Base):
    __tablename__ = "workspaces"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(255), unique=True)


class Source(Base):
    __tablename__ = "sources"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    workspace_id: Mapped[int] = mapped_column(ForeignKey("workspaces.id"))
    # kind: pdf_book | pdf_presentation | transcript
    kind: Mapped[str] = mapped_column(String(32))
    title: Mapped[str] = mapped_column(String(512))
    author: Mapped[str | None] = mapped_column(String(255), nullable=True)
    publisher: Mapped[str | None] = mapped_column(String(255), nullable=True)
    language: Mapped[str] = mapped_column(String(8), default="pl")
    published_at: Mapped[date | None] = mapped_column(Date, nullable=True)
    jurisdiction: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # source_role: poradnik | doradcze | program_ochrony | praktyka_prowadzacego
    source_role: Mapped[str] = mapped_column(String(32))
    rights_status: Mapped[str] = mapped_column(String(32), default="confirmed")

    versions: Mapped[list["SourceVersion"]] = relationship(back_populates="source")


class SourceVersion(Base):
    __tablename__ = "source_versions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source_id: Mapped[int] = mapped_column(ForeignKey("sources.id"))
    sha256: Mapped[str] = mapped_column(String(64), index=True)
    object_key: Mapped[str] = mapped_column(String(1024))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    effective_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    # extraction_status: pending | in_progress | done | error
    extraction_status: Mapped[str] = mapped_column(String(32), default="pending")

    source: Mapped["Source"] = relationship(back_populates="versions")


class SourcePage(Base):
    __tablename__ = "source_pages"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source_version_id: Mapped[int] = mapped_column(
        ForeignKey("source_versions.id"), index=True
    )
    page_index: Mapped[int] = mapped_column(Integer)
    rendered_object_key: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    extracted_text: Mapped[str] = mapped_column(Text, default="")
    # extraction_method: pdf_text_layer | ocr
    extraction_method: Mapped[str] = mapped_column(String(32), default="pdf_text_layer")

    __table_args__ = (UniqueConstraint("source_version_id", "page_index"),)


class SourceTranscriptSegment(Base):
    __tablename__ = "source_transcript_segments"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source_version_id: Mapped[int] = mapped_column(
        ForeignKey("source_versions.id"), index=True
    )
    sequence_no: Mapped[int] = mapped_column(Integer)
    speaker_label: Mapped[str | None] = mapped_column(String(128), nullable=True)
    timestamp_start: Mapped[str | None] = mapped_column(String(16), nullable=True)
    timestamp_end: Mapped[str | None] = mapped_column(String(16), nullable=True)
    text: Mapped[str] = mapped_column(Text)
    extraction_method: Mapped[str] = mapped_column(String(32), default="srt")

    __table_args__ = (UniqueConstraint("source_version_id", "sequence_no"),)


class DocumentSection(Base):
    __tablename__ = "document_sections"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source_version_id: Mapped[int] = mapped_column(
        ForeignKey("source_versions.id"), index=True
    )
    parent_section_id: Mapped[int | None] = mapped_column(
        ForeignKey("document_sections.id"), nullable=True
    )
    title: Mapped[str] = mapped_column(String(512))
    level: Mapped[int] = mapped_column(Integer)
    path_json: Mapped[list] = mapped_column(JSONB)
    sequence_no: Mapped[int] = mapped_column(Integer)
    structure_confidence: Mapped[float] = mapped_column(Float)
    # review_status: ok | needs_review
    review_status: Mapped[str] = mapped_column(String(32), default="ok")


class SourceBlock(Base):
    __tablename__ = "source_blocks"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    page_id: Mapped[int | None] = mapped_column(
        ForeignKey("source_pages.id"), nullable=True, index=True
    )
    section_id: Mapped[int | None] = mapped_column(
        ForeignKey("document_sections.id"), nullable=True, index=True
    )
    parent_id: Mapped[int | None] = mapped_column(
        ForeignKey("source_blocks.id"), nullable=True
    )
    sequence_no: Mapped[int] = mapped_column(Integer)
    # block_type: heading | paragraph | table_candidate | transcript_segment
    block_type: Mapped[str] = mapped_column(String(32))
    text: Mapped[str] = mapped_column(Text)
    bbox_json: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    heading_path_json: Mapped[list] = mapped_column(JSONB, default=list)
    table_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    visual_asset_id: Mapped[int | None] = mapped_column(
        ForeignKey("source_visual_assets.id"), nullable=True
    )
    row_no: Mapped[int | None] = mapped_column(Integer, nullable=True)
    cell_no: Mapped[int | None] = mapped_column(Integer, nullable=True)
    transcript_segment_id: Mapped[int | None] = mapped_column(
        ForeignKey("source_transcript_segments.id"), nullable=True
    )

    section: Mapped["DocumentSection | None"] = relationship()
    page: Mapped["SourcePage | None"] = relationship()


class SourceVisualAsset(Base):
    __tablename__ = "source_visual_assets"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source_version_id: Mapped[int] = mapped_column(
        ForeignKey("source_versions.id"), index=True
    )
    page_id: Mapped[int | None] = mapped_column(
        ForeignKey("source_pages.id"), nullable=True
    )
    source_slide_no: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # visual_type: slide_caption (jedyny typ produkowany w Etapie A)
    visual_type: Mapped[str] = mapped_column(String(32), default="slide_caption")
    title: Mapped[str | None] = mapped_column(String(512), nullable=True)
    caption_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    extracted_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    bbox_json: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    locator_json: Mapped[dict] = mapped_column(JSONB)
    # review_status: candidate | confirmed | rejected
    review_status: Mapped[str] = mapped_column(String(32), default="candidate")


class Evidence(Base):
    """Schemat gotowy od Etapu A; wiersze zaczynają powstawać w Etapie B."""

    __tablename__ = "evidence"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source_block_id: Mapped[int] = mapped_column(
        ForeignKey("source_blocks.id"), index=True
    )
    quote_text: Mapped[str] = mapped_column(Text)
    start_offset: Mapped[int] = mapped_column(Integer)
    end_offset: Mapped[int] = mapped_column(Integer)
    bbox_json: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    locator_json: Mapped[dict] = mapped_column(JSONB)
    # evidence_status: draft | approved | rejected
    evidence_status: Mapped[str] = mapped_column(String(32), default="draft")


class VectorIndexEntry(Base):
    __tablename__ = "vector_index_entries"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source_block_id: Mapped[int] = mapped_column(
        ForeignKey("source_blocks.id"), unique=True, index=True
    )
    source_version_id: Mapped[int] = mapped_column(ForeignKey("source_versions.id"))
    qdrant_point_id: Mapped[str] = mapped_column(String(64))
    embedding_model: Mapped[str] = mapped_column(String(128))
    content_hash: Mapped[str] = mapped_column(String(64))
    # status: ok | error
    status: Mapped[str] = mapped_column(String(32), default="ok")
    indexed_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class ReviewTask(Base):
    __tablename__ = "review_tasks"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # task_type: structure_review (jedyny typ w Etapie A)
    task_type: Mapped[str] = mapped_column(String(32))
    # target_type: document_section
    target_type: Mapped[str] = mapped_column(String(32))
    target_id: Mapped[int] = mapped_column(Integer)
    priority: Mapped[int] = mapped_column(Integer, default=0)
    # status: open | resolved
    status: Mapped[str] = mapped_column(String(32), default="open")
    question_json: Mapped[dict] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
