from fastapi.testclient import TestClient

from app.api.main import app

client = TestClient(app)


def test_review_tasks_page_loads():
    response = client.get("/review-tasks")
    assert response.status_code == 200
    assert "Kolejka weryfikacji" in response.text


def test_review_tasks_page_filters_by_type():
    response = client.get("/review-tasks", params={"task_type": "condition_review"})
    assert response.status_code == 200
    assert "condition_review" in response.text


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
