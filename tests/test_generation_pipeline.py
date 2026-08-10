"""Etap C9: pipeline.py z zamockowanym retrieval+LLM (wzorem
tests/test_extraction_pipeline.py, B9) - sprawdza cykl draft/blocked na
spreparowanych danych, niezalezny od stanu realnej bazy/sieci."""

from unittest.mock import MagicMock

import pytest
from pydantic import ValidationError

from app.config import settings
from app.db.base import SessionLocal
from app.db.models import (
    DocumentVersion,
    Evidence,
    PipelineRun,
    Source,
    SourceBlock,
    SourcePage,
    SourceStatement,
    SourceVersion,
    Subject,
    Workspace,
)
from app.generation import pipeline as pipeline_module
from app.generation.retrieval import SectionRetrieval
from app.ingest.storage import get_client

NOT_STATED = {"context_state": "not_stated", "items": []}

FAKE_TEMPLATE = {
    "code": "test_template",
    "title": "Material testowy",
    "subject_name": "pytest-tmp-gen-subject",
    "sections": [
        {"code": "sec_a", "label": "Sekcja A", "required_topics": ["x"]},
        {"code": "sec_b", "label": "Sekcja B", "required_topics": []},
    ],
}


@pytest.fixture
def scenario():
    db = SessionLocal()
    ws = Workspace(name="pytest-tmp-gen-ws")
    db.add(ws)
    db.commit()
    subject = Subject(workspace_id=ws.id, name="pytest-tmp-gen-subject", status="approved")
    db.add(subject)
    db.commit()
    source = Source(workspace_id=ws.id, kind="pdf_book", title="Ksiazka", source_role="poradnik", rights_status="confirmed")
    db.add(source)
    db.commit()
    version = SourceVersion(source_id=source.id, sha256="x", object_key="u")
    db.add(version)
    db.commit()
    page = SourcePage(source_version_id=version.id, page_index=1, extracted_text="")
    db.add(page)
    db.commit()
    block = SourceBlock(page_id=page.id, section_id=None, sequence_no=0, block_type="paragraph", text="tekst", heading_path_json=[])
    db.add(block)
    db.commit()
    evidence = Evidence(
        source_block_id=block.id, quote_text="cytat", start_offset=0, end_offset=5,
        locator_json={}, evidence_status="approved",
    )
    db.add(evidence)
    db.commit()
    statement = SourceStatement(
        source_version_id=version.id, statement_kind="descriptive_fact", assertion_mode="is",
        text="tekst", evidence_id=evidence.id, conditions_json=NOT_STATED, status="approved",
    )
    db.add(statement)
    db.commit()

    yield db, subject, evidence

    db.query(SourceStatement).filter_by(id=statement.id).delete()
    db.query(Evidence).filter_by(id=evidence.id).delete()
    db.query(SourceBlock).filter_by(id=block.id).delete()
    db.query(SourcePage).filter_by(id=page.id).delete()
    db.query(SourceVersion).filter_by(id=version.id).delete()
    db.query(Source).filter_by(id=source.id).delete()
    db.query(Subject).filter_by(id=subject.id).delete()
    db.query(Workspace).filter_by(id=ws.id).delete()
    db.commit()
    db.close()


def _fake_retrieve_section_factory(evidence_id: int, fact_id: int | None):
    def _fake(db, section, subject):
        if section["code"] == "sec_a":
            return SectionRetrieval(
                code="sec_a",
                status="has_data",
                llm_context={"topics": {"x": {"concept_label": "X", "bundles": [], "facts": []}}},
                source_set={
                    "topics": {
                        "x": {
                            "context_bundle_ids": [],
                            "fact_ids_offered": [f"f_{fact_id}"] if fact_id else [],
                            "evidence_ids_offered": [f"e_{evidence_id}"],
                        }
                    }
                },
            )
        return SectionRetrieval(code=section["code"], status="no_data")

    return _fake


def test_generate_document_version_produces_draft_with_clean_output(scenario, monkeypatch):
    db, subject, evidence = scenario

    monkeypatch.setattr(pipeline_module, "get_template", lambda code: FAKE_TEMPLATE)
    monkeypatch.setattr(pipeline_module, "retrieve_section", _fake_retrieve_section_factory(evidence.id, None))
    monkeypatch.setattr(
        pipeline_module.llm,
        "generate_section",
        MagicMock(
            return_value={
                "blocks": [
                    {
                        "type": "paragraph",
                        "text_template": "Opis jakosciowy bez liczby.",
                        "fact_refs": [],
                        "evidence_refs": [f"e_{evidence.id}"],
                        "statement_refs": [],
                    }
                ]
            }
        ),
    )

    document_version_id = pipeline_module.generate_document_version("test_template")
    run_id = db.query(PipelineRun).filter_by(run_type="generation").order_by(PipelineRun.id.desc()).first().id

    try:
        version = db.get(DocumentVersion, document_version_id)
        assert version.status == "draft"
        assert version.generated_pdf_object_key is not None
        assert version.document_ir_json["sections"][0]["status"] == "has_data"
        assert version.document_ir_json["sections"][1]["status"] == "no_data"

        run = db.get(PipelineRun, run_id)
        assert run.status == "done"
    finally:
        _cleanup(db, document_version_id, run_id)


def test_generate_document_version_produces_blocked_when_audit_fails(scenario, monkeypatch):
    db, subject, evidence = scenario

    monkeypatch.setattr(pipeline_module, "get_template", lambda code: FAKE_TEMPLATE)
    monkeypatch.setattr(pipeline_module, "retrieve_section", _fake_retrieve_section_factory(evidence.id, None))
    monkeypatch.setattr(
        pipeline_module.llm,
        "generate_section",
        MagicMock(
            return_value={
                "blocks": [
                    {
                        "type": "paragraph",
                        "text_template": "Wartosc to 42 stopnie, bez slotu.",
                        "fact_refs": [],
                        "evidence_refs": [f"e_{evidence.id}"],
                        "statement_refs": [],
                    }
                ]
            }
        ),
    )

    document_version_id = pipeline_module.generate_document_version("test_template")
    run_id = db.query(PipelineRun).filter_by(run_type="generation").order_by(PipelineRun.id.desc()).first().id

    try:
        version = db.get(DocumentVersion, document_version_id)
        assert version.status == "blocked"
        assert version.generated_pdf_object_key is None
        violations = version.document_ir_json["violations"]
        assert any(v["rule"] == "bare_number_outside_slot" for v in violations)
    finally:
        _cleanup(db, document_version_id, run_id)


def test_generate_document_version_raises_on_malformed_llm_response(scenario, monkeypatch):
    """Dowod, ze app/generation/ir.py nie jest martwym kodem: walidacja
    pydantic w pipeline.py faktycznie odpala sie i zatrzymuje przetwarzanie
    z czytelnym bledem, zanim malformowany dict dotrze do audit.py/render.py."""
    db, subject, evidence = scenario

    monkeypatch.setattr(pipeline_module, "get_template", lambda code: FAKE_TEMPLATE)
    monkeypatch.setattr(pipeline_module, "retrieve_section", _fake_retrieve_section_factory(evidence.id, None))
    monkeypatch.setattr(
        pipeline_module.llm,
        "generate_section",
        MagicMock(return_value={"blocks": [{"type": "paragraph"}]}),  # brak wymaganego text_template
    )

    with pytest.raises(ValidationError):
        pipeline_module.generate_document_version("test_template")

    run = db.query(PipelineRun).filter_by(run_type="generation").order_by(PipelineRun.id.desc()).first()
    assert run.status == "error"
    db.query(PipelineRun).filter_by(id=run.id).delete()
    db.commit()


def _cleanup(db, document_version_id: int, run_id: int) -> None:
    """id-y przechwycone od razu po wywolaniu generate_document_version()
    (nie query "najnowszy run_type=generation" w finally) - inaczej test
    moglby usunac prawdziwy PipelineRun z realnego uzycia CLI, nie tylko
    swoj wlasny."""
    version = db.get(DocumentVersion, document_version_id)
    if version is not None and version.generated_pdf_object_key:
        get_client().delete_object(Bucket=settings.minio_bucket, Key=version.generated_pdf_object_key)

    db.query(DocumentVersion).filter_by(id=document_version_id).delete()
    db.query(PipelineRun).filter_by(id=run_id).delete()
    db.commit()
