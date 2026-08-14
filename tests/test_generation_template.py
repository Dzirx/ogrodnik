"""build_custom_template (patrz docs/plans) - redaktor sam wpisuje temat
materialu, zamiast wybierac jedyny zahardkodowany TEMPLATE. Testy czysto
funkcyjne (bez LLM/RQ) - tylko dopasowanie tekstowe do slownika pojec."""

from app.db.base import SessionLocal
from app.db.models import Concept, Workspace
from app.generation.template import build_custom_template


def _make_workspace_with_concepts(db, *labels_and_codes):
    ws = Workspace(name="pytest-tmp-generation-template")
    db.add(ws)
    db.commit()
    concepts = []
    for label, code in labels_and_codes:
        concept = Concept(workspace_id=ws.id, code=code, label=label, data_type="numeric", status="approved")
        db.add(concept)
        concepts.append(concept)
    db.commit()
    return ws, concepts


def _cleanup(db, ws, concepts):
    for c in concepts:
        db.delete(c)
    db.delete(ws)
    db.commit()


def test_build_custom_template_matches_one_concept_and_adds_general_section():
    db = SessionLocal()
    ws, concepts = _make_workspace_with_concepts(db, ("Temperatura kiełkowania", "temperatura_kielkowania"))
    try:
        template = build_custom_template(
            db, ws.id, "", "Artykuł o temperaturze kiełkowania pomidora"
        )

        codes = [s["code"] for s in template["sections"]]
        assert "topic_temperatura_kielkowania" in codes
        assert "general" in codes
        assert len(template["sections"]) == 2

        matched = next(s for s in template["sections"] if s["code"] == "topic_temperatura_kielkowania")
        assert matched["required_topics"] == ["temperatura_kielkowania"]
        general = next(s for s in template["sections"] if s["code"] == "general")
        assert general["required_topics"] == []
    finally:
        _cleanup(db, ws, concepts)
        db.close()


def test_build_custom_template_matches_two_concepts_each_gets_own_section():
    db = SessionLocal()
    ws, concepts = _make_workspace_with_concepts(
        db,
        ("Temperatura kiełkowania", "temperatura_kielkowania"),
        ("Odczyn pH", "ph"),
    )
    try:
        template = build_custom_template(
            db, ws.id, "", "Temperatura kiełkowania i odczyn pH podłoża"
        )

        by_code = {s["code"]: s for s in template["sections"]}
        assert len(template["sections"]) == 3  # 2 dopasowane + general
        assert by_code["topic_temperatura_kielkowania"]["required_topics"] == ["temperatura_kielkowania"]
        assert by_code["topic_ph"]["required_topics"] == ["ph"]
    finally:
        _cleanup(db, ws, concepts)
        db.close()


def test_build_custom_template_without_any_match_has_only_general_section():
    db = SessionLocal()
    ws, concepts = _make_workspace_with_concepts(db, ("Temperatura kiełkowania", "temperatura_kielkowania"))
    try:
        template = build_custom_template(db, ws.id, "", "Choroby grzybowe pomidora")

        assert len(template["sections"]) == 1
        assert template["sections"][0]["code"] == "general"
        assert template["sections"][0]["required_topics"] == []
    finally:
        _cleanup(db, ws, concepts)
        db.close()


def test_build_custom_template_empty_title_uses_topic_description():
    db = SessionLocal()
    ws, concepts = _make_workspace_with_concepts(db)
    try:
        template = build_custom_template(db, ws.id, "", "Choroby grzybowe pomidora")

        assert template["title"] == "Choroby grzybowe pomidora"
    finally:
        _cleanup(db, ws, concepts)
        db.close()


def test_build_custom_template_uses_explicit_title_when_given():
    db = SessionLocal()
    ws, concepts = _make_workspace_with_concepts(db)
    try:
        template = build_custom_template(db, ws.id, "Mój rozdział", "Choroby grzybowe pomidora")

        assert template["title"] == "Mój rozdział"
    finally:
        _cleanup(db, ws, concepts)
        db.close()
