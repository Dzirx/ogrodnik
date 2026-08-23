from fastapi.testclient import TestClient

from app.api.main import app
from app.db.base import SessionLocal
from app.db.models import (
    Concept,
    Evidence,
    Fact,
    FactEvidence,
    ReviewTask,
    Source,
    SourceBlock,
    SourcePage,
    SourceStatement,
    SourceVersion,
    Workspace,
)

client = TestClient(app)

NOT_STATED = {"context_state": "not_stated", "items": []}


def test_review_tasks_page_loads():
    response = client.get("/review-tasks")
    assert response.status_code == 200
    assert "Kolejka weryfikacji" in response.text


def test_review_tasks_page_filters_by_type():
    response = client.get("/review-tasks", params={"task_type": "condition_review"})
    assert response.status_code == 200
    assert "condition_review" in response.text


def test_review_tasks_page_shows_concept_review():
    # Od zmiany produktowej 2026-08-13 (_resolve_concept juz nie tworzy
    # concept_review - kategoryzacja pojec oddana AI) pipeline nie generuje
    # nowych zadan tego typu, a istniejacy backlog zostaje jednorazowo
    # zamkniety przez auto_approve_pending_concepts() - bez wlasnej fixture
    # ten test zalezalby od przypadkowego stanu bazy (patrz
    # test_review_tasks_page_excludes_structure_review dla tego samego wzorca).
    db = SessionLocal()
    ws = Workspace(name="pytest-tmp-viewer-concept-review")
    db.add(ws)
    db.commit()
    concept = Concept(
        workspace_id=ws.id,
        code="pytest_marker_concept_xyz",
        label="PYTEST_CONCEPT_REVIEW_MARKER_XYZ",
        data_type="text",
        status="candidate",
    )
    db.add(concept)
    db.commit()
    task = ReviewTask(
        task_type="concept_review",
        target_type="concept",
        target_id=concept.id,
        question_json={"label": concept.label},
    )
    db.add(task)
    db.commit()
    task_id, concept_id = task.id, concept.id

    try:
        response = client.get("/review-tasks", params={"task_type": "concept_review"})
        assert response.status_code == 200
        assert "concept_review" in response.text
        assert "Nowe pojęcie" in response.text
        assert "PYTEST_CONCEPT_REVIEW_MARKER_XYZ" in response.text
    finally:
        db.query(ReviewTask).filter_by(id=task_id).delete()
        db.query(Concept).filter_by(id=concept_id).delete()
        db.query(Workspace).filter_by(id=ws.id).delete()
        db.commit()
        db.close()


def test_review_tasks_page_shows_paragraph_context_for_concept_review_fact():
    # Skarga redaktora (feedback po wdrozeniu na VPS): sam krotki cytat
    # (Evidence.quote_text) nie daje kontekstu do oceny faktu w
    # concept_review/conflict_review - _fact_display teraz dokleja caly
    # akapit zrodlowy (SourceBlock.text). Ten test pilnuje, zeby ten pelny
    # akapit faktycznie trafial na strone (nie tylko krotki cytat).
    db = SessionLocal()
    ws = Workspace(name="pytest-tmp-viewer-concept-paragraph")
    db.add(ws)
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
    block = SourceBlock(
        page_id=page.id,
        section_id=None,
        sequence_no=0,
        block_type="paragraph",
        text="PYTEST_PARAGRAPH_CONTEXT_MARKER_XYZ cala tresc akapitu.",
        heading_path_json=[],
    )
    db.add(block)
    db.commit()
    evidence = Evidence(source_block_id=block.id, quote_text="krotki cytat", start_offset=0, end_offset=5, locator_json={}, evidence_status="approved")
    db.add(evidence)
    db.commit()
    statement = SourceStatement(source_version_id=version.id, statement_kind="descriptive_fact", assertion_mode="is", text="t", evidence_id=evidence.id, conditions_json=NOT_STATED, status="approved")
    db.add(statement)
    db.commit()
    concept = Concept(workspace_id=ws.id, code="pytest_marker_concept_ctx", label="PYTEST_CONCEPT_CTX", data_type="text", status="approved")
    db.add(concept)
    db.commit()
    fact = Fact(source_statement_id=statement.id, concept_id=concept.id, original_value_json={"type": "text", "value": "v"}, original_value_text="v", conditions_json=NOT_STATED, status="approved")
    db.add(fact)
    db.commit()
    db.add(FactEvidence(fact_id=fact.id, evidence_id=evidence.id, role="primary"))
    db.commit()
    task = ReviewTask(
        task_type="concept_review",
        target_type="concept",
        target_id=concept.id,
        question_json={"label": concept.label},
    )
    db.add(task)
    db.commit()

    ids = dict(task_id=task.id, concept_id=concept.id, fact_id=fact.id, statement_id=statement.id, evidence_id=evidence.id, block_id=block.id, page_id=page.id, version_id=version.id, source_id=source.id, ws_id=ws.id)

    try:
        response = client.get("/review-tasks", params={"task_type": "concept_review"})
        assert response.status_code == 200
        assert "PYTEST_PARAGRAPH_CONTEXT_MARKER_XYZ" in response.text
    finally:
        db.query(ReviewTask).filter_by(id=ids["task_id"]).delete()
        db.query(FactEvidence).filter_by(fact_id=ids["fact_id"]).delete()
        db.query(Fact).filter_by(id=ids["fact_id"]).delete()
        db.query(Concept).filter_by(id=ids["concept_id"]).delete()
        db.query(SourceStatement).filter_by(id=ids["statement_id"]).delete()
        db.query(Evidence).filter_by(id=ids["evidence_id"]).delete()
        db.query(SourceBlock).filter_by(id=ids["block_id"]).delete()
        db.query(SourcePage).filter_by(id=ids["page_id"]).delete()
        db.query(SourceVersion).filter_by(id=ids["version_id"]).delete()
        db.query(Source).filter_by(id=ids["source_id"]).delete()
        db.query(Workspace).filter_by(id=ids["ws_id"]).delete()
        db.commit()
        db.close()


def test_review_tasks_page_excludes_structure_review():
    # structure_review nigdy nie ma zadnej akcji do wykonania w GUI (decide()
    # go nie obsluguje) - review_tasks_list go wyklucza bezwarunkowo, nawet
    # przy jawnym filtrze w URL. Bez tego testu zaden istniejacy test nie
    # wykrylby przypadkowego przywrocenia tego typu do widoku.
    db = SessionLocal()
    task = ReviewTask(
        task_type="structure_review",
        target_type="document_section",
        target_id=999999999,
        question_json={"title": "PYTEST_STRUCTURE_REVIEW_MARKER_XYZ", "reason": "test", "confidence": 0.1},
    )
    db.add(task)
    db.commit()
    task_id = task.id

    try:
        response_all = client.get("/review-tasks")
        assert response_all.status_code == 200
        assert "PYTEST_STRUCTURE_REVIEW_MARKER_XYZ" not in response_all.text
        assert "Struktura dokumentu" not in response_all.text

        response_filtered = client.get("/review-tasks", params={"task_type": "structure_review"})
        assert response_filtered.status_code == 200
        assert "PYTEST_STRUCTURE_REVIEW_MARKER_XYZ" not in response_filtered.text
    finally:
        db.query(ReviewTask).filter_by(id=task_id).delete()
        db.commit()
        db.close()


def test_concepts_page_lists_seeded_concepts():
    response = client.get("/concepts")
    assert response.status_code == 200
    assert "temperatura_kielkowania" in response.text


def test_concept_facts_page_for_unknown_id_returns_404():
    response = client.get("/concepts/999999/facts")
    assert response.status_code == 404


def test_concept_facts_page_loads_for_existing_concept():
    concepts_page = client.get("/concepts")
    assert "/concepts/" in concepts_page.text

    import re

    match = re.search(r'/concepts/(\d+)/facts">ph<', concepts_page.text)
    assert match, "nie znaleziono linku do pojecia 'ph' na liscie koncepcji"
    concept_id = match.group(1)

    response = client.get(f"/concepts/{concept_id}/facts")
    assert response.status_code == 200
