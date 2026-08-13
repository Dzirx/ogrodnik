"""Smoke testy nowego, mutujacego routera app/api/routers/editor.py (wzorem
tests/test_viewer_review_and_concepts.py - TestClient na realnej dev DB, bez
mockowania). Trasy odpalajace RQ joby wolajace LLM (materials/generate,
versions/actions/extract-facts) sa juz pokryte przez underlying funkcje z
mockowanym LLM w test_generation_pipeline.py/test_extraction_pipeline.py -
tutaj sprawdzamy tylko warstwe HTTP (parsowanie formularza, redirect, kody
bledow), nie powtarzamy kosztownych wywolan LLM w kazdym uruchomieniu testow."""

import io

import pytest
from fastapi.testclient import TestClient

from app.api.main import app
from app.db.base import SessionLocal
from app.db.models import (
    Concept,
    ConceptAlias,
    Decision,
    Evidence,
    Fact,
    ReviewTask,
    Source,
    SourceBlock,
    SourceStatement,
    SourceTranscriptSegment,
    SourceVersion,
    Workspace,
)

client = TestClient(app)


def test_new_source_form_loads():
    response = client.get("/sources/new")
    assert response.status_code == 200
    assert "Dodaj nowe źródło" in response.text


def test_job_status_for_unknown_job_returns_404():
    response = client.get("/jobs/nie-istnieje-123", follow_redirects=False)
    assert response.status_code == 404


def test_version_action_unknown_returns_404():
    response = client.post("/versions/1/actions/nieznana-akcja", follow_redirects=False)
    assert response.status_code == 404


@pytest.fixture
def workspace():
    db = SessionLocal()
    ws = Workspace(name="pytest-tmp-editor-routes")
    db.add(ws)
    db.commit()

    yield db, ws.id

    db.commit()
    sources = db.query(Source).filter_by(workspace_id=ws.id).all()
    version_ids = [v.id for s in sources for v in db.query(SourceVersion).filter_by(source_id=s.id).all()]
    statement_ids = [
        st.id for vid in version_ids for st in db.query(SourceStatement).filter_by(source_version_id=vid).all()
    ]
    fact_ids = [f.id for sid in statement_ids for f in db.query(Fact).filter_by(source_statement_id=sid).all()]
    task_ids = [
        t.id
        for t in db.query(ReviewTask)
        .filter(ReviewTask.target_type == "source_statement", ReviewTask.target_id.in_(statement_ids))
        .all()
    ]
    remaining_statements = db.query(SourceStatement).filter(SourceStatement.id.in_(statement_ids)).all()
    evidence_ids = [st.evidence_id for st in remaining_statements if st.evidence_id]
    block_ids = [e.source_block_id for e in db.query(Evidence).filter(Evidence.id.in_(evidence_ids)).all()]
    segment_ids = [
        seg.id for vid in version_ids for seg in db.query(SourceTranscriptSegment).filter_by(source_version_id=vid).all()
    ]

    concept_ids = [c.id for c in db.query(Concept).filter_by(workspace_id=ws.id).all()]
    concept_task_ids = [
        t.id
        for t in db.query(ReviewTask)
        .filter(ReviewTask.target_type == "concept", ReviewTask.target_id.in_(concept_ids))
        .all()
    ]

    db.query(Decision).filter(Decision.task_id.in_(task_ids + concept_task_ids)).delete(synchronize_session=False)
    db.query(ReviewTask).filter(ReviewTask.id.in_(task_ids + concept_task_ids)).delete(synchronize_session=False)
    db.query(Fact).filter(Fact.id.in_(fact_ids)).delete(synchronize_session=False)
    db.query(SourceStatement).filter(SourceStatement.id.in_(statement_ids)).delete(synchronize_session=False)
    db.query(Evidence).filter(Evidence.id.in_(evidence_ids)).delete(synchronize_session=False)
    db.query(SourceBlock).filter(SourceBlock.id.in_(block_ids)).delete(synchronize_session=False)
    db.query(SourceTranscriptSegment).filter(SourceTranscriptSegment.id.in_(segment_ids)).delete(synchronize_session=False)
    db.query(SourceVersion).filter(SourceVersion.id.in_(version_ids)).delete(synchronize_session=False)
    db.query(Source).filter_by(workspace_id=ws.id).delete()
    db.query(ConceptAlias).filter(ConceptAlias.concept_id.in_(concept_ids)).delete(synchronize_session=False)
    db.query(Concept).filter_by(workspace_id=ws.id).delete(synchronize_session=False)
    db.query(Workspace).filter_by(id=ws.id).delete()
    db.commit()
    db.close()


def _make_extraction_review_task(db, workspace_id):
    source = Source(workspace_id=workspace_id, kind="pdf_book", title="T", source_role="poradnik", rights_status="confirmed")
    db.add(source)
    db.commit()
    version = SourceVersion(source_id=source.id, sha256="x", object_key="unused")
    db.add(version)
    db.commit()
    block = SourceBlock(section_id=None, sequence_no=0, block_type="paragraph", text="tekst", heading_path_json=[])
    db.add(block)
    db.commit()
    evidence = Evidence(source_block_id=block.id, quote_text="tekst", start_offset=0, end_offset=5, locator_json={}, evidence_status="draft")
    db.add(evidence)
    db.commit()
    statement = SourceStatement(
        source_version_id=version.id, statement_kind="descriptive_fact", assertion_mode="is",
        text="tekst", evidence_id=evidence.id, conditions_json={"context_state": "not_stated", "items": []},
        status="pending_review",
    )
    db.add(statement)
    db.commit()
    fact = Fact(
        source_statement_id=statement.id, original_value_json={"type": "scalar", "value": 1, "unit": None},
        conditions_json={"context_state": "not_stated", "items": []}, status="pending_review",
    )
    db.add(fact)
    db.commit()
    task = ReviewTask(task_type="extraction_review", target_type="source_statement", target_id=statement.id, question_json={"reason": "test"})
    db.add(task)
    db.commit()
    return statement, fact, task


def test_decide_route_approves_via_http_form(workspace):
    db, workspace_id = workspace
    statement, fact, task = _make_extraction_review_task(db, workspace_id)

    response = client.post(
        f"/review-tasks/{task.id}/decide",
        data={"action": "approve", "status": "open", "task_type": "extraction_review", "decided_by": "http-test"},
        follow_redirects=False,
    )

    assert response.status_code == 303
    assert response.headers["location"] == "/review-tasks?status=open&task_type=extraction_review"
    db.refresh(task)
    db.refresh(statement)
    assert task.status == "resolved"
    assert statement.status == "approved"


def test_decide_route_surfaces_error_in_redirect_query(workspace):
    db, workspace_id = workspace
    _statement, _fact, task = _make_extraction_review_task(db, workspace_id)
    client.post(f"/review-tasks/{task.id}/decide", data={"action": "approve", "status": "open"})

    response = client.post(
        f"/review-tasks/{task.id}/decide",
        data={"action": "approve", "status": "open"},
        follow_redirects=False,
    )

    assert response.status_code == 303
    assert "error=" in response.headers["location"]


def _make_concept_review_task(db, workspace_id, code="test_koncept"):
    concept = Concept(workspace_id=workspace_id, code=code, label=code, data_type="text", status="candidate")
    db.add(concept)
    db.commit()
    task = ReviewTask(
        task_type="concept_review", target_type="concept", target_id=concept.id,
        question_json={"label": concept.label},
    )
    db.add(task)
    db.commit()
    return concept, task


def test_decide_route_approves_concept_with_data_type_override(workspace):
    db, workspace_id = workspace
    concept, task = _make_concept_review_task(db, workspace_id)

    response = client.post(
        f"/review-tasks/{task.id}/decide",
        data={"action": "approve", "status": "open", "task_type": "concept_review", "concept_data_type": "numeric", "decided_by": "http-test"},
        follow_redirects=False,
    )

    assert response.status_code == 303
    db.refresh(concept)
    db.refresh(task)
    assert task.status == "resolved"
    assert concept.status == "approved"
    assert concept.data_type == "numeric"


def test_approve_fact_route_redirects_to_concept_facts(workspace):
    db, workspace_id = workspace
    _statement, fact, _task = _make_extraction_review_task(db, workspace_id)
    fact.status = "candidate"
    fact.concept_id = None
    db.commit()

    response = client.post(f"/facts/{fact.id}/approve", data={}, follow_redirects=False)

    assert response.status_code == 303
    # concept_id is None w tym fixture (bez slownika Concept) -> fallback na /concepts
    assert response.headers["location"] == "/concepts"
    db.refresh(fact)
    assert fact.status == "approved"


def test_upload_source_creates_version_and_enqueues_ingest(workspace, monkeypatch):
    # Rzeczywisty upload przez HTTP (register_source_version, tempfile, MinIO)
    # jest juz reczne zweryfikowany end-to-end na prawdziwym pliku SRT. Tutaj
    # podmieniamy tylko enqueue, zeby test nie zlecil realnego joba workerowi -
    # usuwamy SourceVersion natychmiast po asercji, a worker przetwarzajacy
    # jednoczesnie ten sam rekord w tle wprowadzalby scieg wyscigowy (FK
    # error albo osierocone source_blocks), nie cos do akceptowania w testach.
    import app.api.routers.editor as editor_module

    enqueue_calls = []

    class _FakeJob:
        id = "fake-job-id"

    def _fake_enqueue(fn, *args, **kwargs):
        enqueue_calls.append((fn, args, kwargs))
        return _FakeJob()

    monkeypatch.setattr(editor_module.ingest_queue, "enqueue", _fake_enqueue)

    db, workspace_id = workspace
    content = (
        "1\n00:00:00,000 --> 00:00:02,000\nTestowy segment smoke-testu.\n\n"
        "2\n00:00:02,000 --> 00:00:04,000\nDrugi segment.\n"
    ).encode("utf-8")

    response = client.post(
        "/sources",
        files={"file": ("smoke.srt", io.BytesIO(content), "text/plain")},
        data={
            "kind": "transcript",
            "source_role": "praktyka_prowadzacego",
            "title": "HTTP upload smoke test",
            "workspace": "pomidor-pytest-editor-routes",
        },
        follow_redirects=False,
    )

    assert response.status_code == 303
    location = response.headers["location"]
    assert location == "/jobs/fake-job-id?next=/versions/" + location.split("/versions/")[1]
    version_id = int(location.split("/versions/")[1])
    assert len(enqueue_calls) == 1
    assert enqueue_calls[0][1] == (version_id,)

    version = db.get(SourceVersion, version_id)
    assert version is not None
    assert version.source.title == "HTTP upload smoke test"
    assert version.source.kind == "transcript"

    source_id = version.source_id
    ws_id = version.source.workspace_id
    db.query(SourceVersion).filter_by(id=version_id).delete()
    db.query(Source).filter_by(id=source_id).delete()
    db.query(Workspace).filter_by(id=ws_id).delete()
    db.commit()
