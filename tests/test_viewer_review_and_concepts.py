from fastapi.testclient import TestClient

from app.api.main import app
from app.db.base import SessionLocal
from app.db.models import Concept, ReviewTask, Workspace

client = TestClient(app)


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
