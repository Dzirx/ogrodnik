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
    # task_type: structure_review | extraction_review | condition_review | conflict_review
    task_type: Mapped[str] = mapped_column(String(32))
    # target_type: document_section | source_statement | fact | condition_value | conflict_group
    target_type: Mapped[str] = mapped_column(String(32))
    target_id: Mapped[int] = mapped_column(Integer)
    priority: Mapped[int] = mapped_column(Integer, default=0)
    # status: open | resolved
    status: Mapped[str] = mapped_column(String(32), default="open")
    question_json: Mapped[dict] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


# --- Etap B: slowniki, fakty, kolejka decyzji ---------------------------


class Subject(Base):
    __tablename__ = "subjects"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    workspace_id: Mapped[int] = mapped_column(ForeignKey("workspaces.id"))
    name: Mapped[str] = mapped_column(String(255))
    category: Mapped[str | None] = mapped_column(String(64), nullable=True)
    parent_id: Mapped[int | None] = mapped_column(ForeignKey("subjects.id"), nullable=True)
    # status: candidate | approved | rejected | superseded
    status: Mapped[str] = mapped_column(String(32), default="candidate")


class Concept(Base):
    __tablename__ = "concepts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    workspace_id: Mapped[int] = mapped_column(ForeignKey("workspaces.id"))
    code: Mapped[str] = mapped_column(String(64))
    label: Mapped[str] = mapped_column(String(255))
    # data_type: numeric | text | categorical
    data_type: Mapped[str] = mapped_column(String(32), default="numeric")
    canonical_unit: Mapped[str | None] = mapped_column(String(32), nullable=True)
    status: Mapped[str] = mapped_column(String(32), default="candidate")

    __table_args__ = (UniqueConstraint("workspace_id", "code"),)


class ConceptAlias(Base):
    __tablename__ = "concept_aliases"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    concept_id: Mapped[int] = mapped_column(ForeignKey("concepts.id"), index=True)
    alias_text: Mapped[str] = mapped_column(String(255))
    scope: Mapped[str] = mapped_column(String(32), default="workspace")
    confirmed_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    status: Mapped[str] = mapped_column(String(32), default="candidate")


class ConditionDimension(Base):
    __tablename__ = "condition_dimensions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    workspace_id: Mapped[int] = mapped_column(ForeignKey("workspaces.id"))
    code: Mapped[str] = mapped_column(String(64))
    label: Mapped[str] = mapped_column(String(255))
    status: Mapped[str] = mapped_column(String(32), default="candidate")

    __table_args__ = (UniqueConstraint("workspace_id", "code"),)


class ConditionValue(Base):
    __tablename__ = "condition_values"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    dimension_id: Mapped[int] = mapped_column(ForeignKey("condition_dimensions.id"), index=True)
    code: Mapped[str] = mapped_column(String(64))
    label: Mapped[str] = mapped_column(String(255))
    parent_value_id: Mapped[int | None] = mapped_column(
        ForeignKey("condition_values.id"), nullable=True
    )
    status: Mapped[str] = mapped_column(String(32), default="candidate")

    __table_args__ = (UniqueConstraint("dimension_id", "code"),)


class ConditionAlias(Base):
    __tablename__ = "condition_aliases"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    dimension_id: Mapped[int] = mapped_column(ForeignKey("condition_dimensions.id"), index=True)
    value_id: Mapped[int] = mapped_column(ForeignKey("condition_values.id"), index=True)
    alias_text: Mapped[str] = mapped_column(String(255))
    scope: Mapped[str] = mapped_column(String(32), default="workspace")
    confirmed_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    status: Mapped[str] = mapped_column(String(32), default="approved")


class PipelineRun(Base):
    __tablename__ = "pipeline_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # run_type: extraction | comparison
    run_type: Mapped[str] = mapped_column(String(32))
    input_version_id: Mapped[int | None] = mapped_column(
        ForeignKey("source_versions.id"), nullable=True
    )
    model_name: Mapped[str] = mapped_column(String(64))
    prompt_version: Mapped[str] = mapped_column(String(32))
    code_version: Mapped[str] = mapped_column(String(32), default="b1")
    started_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # status: running | done | error
    status: Mapped[str] = mapped_column(String(32), default="running")


class SourceStatement(Base):
    __tablename__ = "source_statements"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source_version_id: Mapped[int] = mapped_column(
        ForeignKey("source_versions.id"), index=True
    )
    subject_id: Mapped[int | None] = mapped_column(ForeignKey("subjects.id"), nullable=True)
    # statement_kind: descriptive_fact | recommendation | practice_observation | opinion
    #                 | regulatory_instruction | procedure | irrelevant_or_administrative
    statement_kind: Mapped[str] = mapped_column(String(32))
    # assertion_mode: is | should | must | may | author_recommends | speaker_observes
    #                 | speaker_opines | conditional | uncertain
    assertion_mode: Mapped[str] = mapped_column(String(32))
    text: Mapped[str] = mapped_column(Text)
    evidence_id: Mapped[int | None] = mapped_column(ForeignKey("evidence.id"), nullable=True)
    conditions_json: Mapped[dict] = mapped_column(JSONB, default=dict)
    extraction_run_id: Mapped[int | None] = mapped_column(
        ForeignKey("pipeline_runs.id"), nullable=True
    )
    # status: candidate | approved | pending_review | rejected | superseded
    status: Mapped[str] = mapped_column(String(32), default="candidate")
    review_reason: Mapped[str | None] = mapped_column(Text, nullable=True)


class Fact(Base):
    __tablename__ = "facts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source_statement_id: Mapped[int] = mapped_column(
        ForeignKey("source_statements.id"), index=True
    )
    subject_id: Mapped[int | None] = mapped_column(ForeignKey("subjects.id"), nullable=True)
    concept_id: Mapped[int | None] = mapped_column(
        ForeignKey("concepts.id"), nullable=True, index=True
    )
    original_value_json: Mapped[dict] = mapped_column(JSONB)
    normalized_value_json: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    original_value_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    conditions_json: Mapped[dict] = mapped_column(JSONB, default=dict)
    context_signature: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # status: candidate | approved | pending_review | rejected | superseded
    status: Mapped[str] = mapped_column(String(32), default="candidate")
    review_reason: Mapped[str | None] = mapped_column(Text, nullable=True)


class FactEvidence(Base):
    __tablename__ = "fact_evidence"

    fact_id: Mapped[int] = mapped_column(ForeignKey("facts.id"), primary_key=True)
    evidence_id: Mapped[int] = mapped_column(ForeignKey("evidence.id"), primary_key=True)
    # role: primary | supporting
    role: Mapped[str] = mapped_column(String(32), default="primary")


class Decision(Base):
    __tablename__ = "decisions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    task_id: Mapped[int | None] = mapped_column(ForeignKey("review_tasks.id"), nullable=True)
    decision_type: Mapped[str] = mapped_column(String(64))
    payload_json: Mapped[dict] = mapped_column(JSONB, default=dict)
    decided_by: Mapped[str] = mapped_column(String(128), default="redaktor")
    decided_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)


class ComparisonRun(Base):
    __tablename__ = "comparison_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    subject_id: Mapped[int] = mapped_column(ForeignKey("subjects.id"))
    concept_id: Mapped[int] = mapped_column(ForeignKey("concepts.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    algorithm_version: Mapped[str] = mapped_column(String(32), default="b7")


class ConflictGroup(Base):
    __tablename__ = "conflict_groups"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    comparison_run_id: Mapped[int] = mapped_column(
        ForeignKey("comparison_runs.id"), index=True
    )
    subject_id: Mapped[int] = mapped_column(ForeignKey("subjects.id"))
    concept_id: Mapped[int] = mapped_column(ForeignKey("concepts.id"))
    # classification: same_value | real_conflict | conditional_variants | unknown_context
    #                 | needs_review
    classification: Mapped[str] = mapped_column(String(32))
    # context_state: complete | partial | unknown | not_stated
    context_state: Mapped[str] = mapped_column(String(32))
    # status: open | resolved
    status: Mapped[str] = mapped_column(String(32), default="open")


class ConflictMember(Base):
    __tablename__ = "conflict_members"

    conflict_group_id: Mapped[int] = mapped_column(
        ForeignKey("conflict_groups.id"), primary_key=True
    )
    fact_id: Mapped[int] = mapped_column(ForeignKey("facts.id"), primary_key=True)


# --- Etap C: retrieval, context_bundle trwaly, wersje materialu ---------


class ContextBundle(Base):
    """Trwaly, audytowalny pakiet kontekstu dla LLM (architektura §6.1).
    W Etapie B budowany efemerycznie (funkcja); w Etapie C zapisywany per
    znaleziony przez retrieval source_block."""

    __tablename__ = "context_bundles"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source_version_id: Mapped[int] = mapped_column(
        ForeignKey("source_versions.id"), index=True
    )
    source_block_id: Mapped[int] = mapped_column(
        ForeignKey("source_blocks.id"), index=True
    )
    section_id: Mapped[int | None] = mapped_column(
        ForeignKey("document_sections.id"), nullable=True
    )
    heading_path_json: Mapped[list] = mapped_column(JSONB, default=list)
    previous_block_id: Mapped[int | None] = mapped_column(
        ForeignKey("source_blocks.id"), nullable=True
    )
    next_block_id: Mapped[int | None] = mapped_column(
        ForeignKey("source_blocks.id"), nullable=True
    )
    related_visual_asset_ids_json: Mapped[list] = mapped_column(JSONB, default=list)
    table_context_json: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    locator_json: Mapped[dict] = mapped_column(JSONB)
    # context_status: ok (jedyna wartosc w Etapie C - bundle powstaje tylko
    # dla blokow faktycznie znalezionych przez retrieval)
    context_status: Mapped[str] = mapped_column(String(32), default="ok")
    context_hash: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)

    __table_args__ = (
        UniqueConstraint(
            "source_block_id", "context_hash", name="uq_context_bundles_source_block_id_context_hash"
        ),
    )


class DocumentVersion(Base):
    """Wynik generowania materialu (architektura §6.1, §9-10). W Etapie C
    status ograniczony do draft/blocked - pelny cykl needs_review/approved
    z reczna redakcja to Etap D."""

    __tablename__ = "document_versions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source_set_json: Mapped[dict] = mapped_column(JSONB)
    document_ir_json: Mapped[dict] = mapped_column(JSONB)
    source_manifest_json: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    generated_pdf_object_key: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    prompt_version: Mapped[str] = mapped_column(String(32))
    model_name: Mapped[str] = mapped_column(String(64))
    # status: draft | blocked
    status: Mapped[str] = mapped_column(String(32), default="draft")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
