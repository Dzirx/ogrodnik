import pytest

from app.db.base import SessionLocal
from app.db.models import (
    ComparisonRun,
    Concept,
    ConflictGroup,
    ConflictMember,
    Decision,
    Fact,
    ReviewTask,
    Source,
    SourceStatement,
    SourceVersion,
    Subject,
    Workspace,
)
from app.extraction.compare import compare_facts


@pytest.fixture
def scenario():
    db = SessionLocal()
    ws = Workspace(name="pytest-tmp-compare")
    db.add(ws)
    db.commit()
    subject = Subject(workspace_id=ws.id, name="pomidor", status="approved")
    db.add(subject)
    db.commit()
    concept = Concept(workspace_id=ws.id, code="test_concept", label="Test", data_type="numeric", status="approved")
    db.add(concept)
    db.commit()
    source = Source(workspace_id=ws.id, kind="pdf_book", title="T", source_role="poradnik", rights_status="confirmed")
    db.add(source)
    db.commit()
    version = SourceVersion(source_id=source.id, sha256="x", object_key="u")
    db.add(version)
    db.commit()

    yield db, ws.id, subject.id, concept.id, version.id

    fact_ids = [f.id for f in db.query(Fact).filter_by(concept_id=concept.id).all()]
    group_ids = [g.id for g in db.query(ConflictGroup).filter_by(concept_id=concept.id).all()]

    task_ids = [
        t.id for t in db.query(ReviewTask).filter(ReviewTask.target_type == "conflict_group", ReviewTask.target_id.in_(group_ids)).all()
    ]
    db.query(Decision).filter(Decision.task_id.in_(task_ids)).delete(synchronize_session=False)
    db.query(ReviewTask).filter(ReviewTask.id.in_(task_ids)).delete(synchronize_session=False)
    db.query(ConflictMember).filter(ConflictMember.conflict_group_id.in_(group_ids)).delete(synchronize_session=False)
    db.query(ConflictGroup).filter(ConflictGroup.id.in_(group_ids)).delete(synchronize_session=False)
    db.query(ComparisonRun).filter_by(concept_id=concept.id).delete(synchronize_session=False)
    db.query(Fact).filter(Fact.id.in_(fact_ids)).delete(synchronize_session=False)
    db.query(SourceStatement).filter_by(source_version_id=version.id).delete(synchronize_session=False)
    db.query(SourceVersion).filter_by(id=version.id).delete()
    db.query(Source).filter_by(id=source.id).delete()
    db.query(Concept).filter_by(id=concept.id).delete()
    db.query(Subject).filter_by(id=subject.id).delete()
    db.query(Workspace).filter_by(id=ws.id).delete()
    db.commit()
    db.close()


def _make_fact(db, version_id, subject_id, concept_id, value_json, conditions_json, status="approved"):
    statement = SourceStatement(
        source_version_id=version_id, statement_kind="descriptive_fact", assertion_mode="is",
        text="t", conditions_json=conditions_json, status=status,
    )
    db.add(statement)
    db.commit()
    fact = Fact(
        source_statement_id=statement.id, subject_id=subject_id, concept_id=concept_id,
        original_value_json=value_json, conditions_json=conditions_json, status=status,
    )
    db.add(fact)
    db.commit()
    return fact


NOT_STATED = {"context_state": "not_stated", "items": []}


def _complete(sig: str):
    return {"context_state": "complete", "context_signature": sig, "items": []}


def _unknown():
    return {"context_state": "unknown", "items": [{"dimension": "d", "value": None, "raw_text": "x", "mapping_status": "unmapped"}]}


def test_fewer_than_two_approved_facts_returns_no_comparison(scenario):
    db, ws_id, subject_id, concept_id, version_id = scenario
    _make_fact(db, version_id, subject_id, concept_id, {"type": "scalar", "value": 1, "unit": None}, NOT_STATED)

    result = compare_facts(subject_id, concept_id)
    assert result["comparison_run_id"] is None


def test_same_value_same_signature_no_review_task(scenario):
    db, ws_id, subject_id, concept_id, version_id = scenario
    _make_fact(db, version_id, subject_id, concept_id, {"type": "range", "min": 6.0, "max": 6.5, "unit": "pH"}, NOT_STATED)
    _make_fact(db, version_id, subject_id, concept_id, {"type": "range", "min": 6.0, "max": 6.5, "unit": "pH"}, NOT_STATED)

    result = compare_facts(subject_id, concept_id)
    assert result["classification_counts"] == {"same_value": 2}

    group = db.query(ConflictGroup).filter_by(comparison_run_id=result["comparison_run_id"]).one()
    assert group.status == "resolved"
    assert db.query(ReviewTask).filter_by(task_type="conflict_review", target_id=group.id).count() == 0


def test_real_conflict_same_signature_different_value_creates_review_task(scenario):
    db, ws_id, subject_id, concept_id, version_id = scenario
    _make_fact(db, version_id, subject_id, concept_id, {"type": "range", "min": 40.0, "max": 60.0, "unit": "cm"}, NOT_STATED)
    _make_fact(db, version_id, subject_id, concept_id, {"type": "range", "min": 40.0, "max": 50.0, "unit": "cm"}, NOT_STATED)

    result = compare_facts(subject_id, concept_id)
    assert result["classification_counts"] == {"real_conflict": 2}

    group = db.query(ConflictGroup).filter_by(comparison_run_id=result["comparison_run_id"]).one()
    assert group.status == "open"
    assert db.query(ReviewTask).filter_by(task_type="conflict_review", target_id=group.id).count() == 1


def test_unknown_context_facts_get_single_review_task_not_per_fact(scenario):
    db, ws_id, subject_id, concept_id, version_id = scenario
    _make_fact(db, version_id, subject_id, concept_id, {"type": "scalar", "value": 22, "unit": "degC"}, _unknown())
    _make_fact(db, version_id, subject_id, concept_id, {"type": "scalar", "value": 20, "unit": "degC"}, _unknown())
    _make_fact(db, version_id, subject_id, concept_id, {"type": "scalar", "value": 25, "unit": "degC"}, _unknown())

    result = compare_facts(subject_id, concept_id)
    assert result["classification_counts"] == {"unknown_context": 3}

    groups = db.query(ConflictGroup).filter_by(comparison_run_id=result["comparison_run_id"]).all()
    tasks = db.query(ReviewTask).filter(
        ReviewTask.task_type == "conflict_review",
        ReviewTask.target_id.in_([g.id for g in groups]),
    ).all()
    assert len(tasks) == 1  # jedno zadanie, nie trzy (kryterium akceptacji #8)


def test_different_signatures_same_value_creates_no_group(scenario):
    db, ws_id, subject_id, concept_id, version_id = scenario
    _make_fact(db, version_id, subject_id, concept_id, {"type": "scalar", "value": 22, "unit": "degC"}, _complete("growing_system=under_cover"))
    _make_fact(db, version_id, subject_id, concept_id, {"type": "scalar", "value": 22, "unit": "degC"}, _complete("growing_system=open_field"))

    result = compare_facts(subject_id, concept_id)
    assert result["classification_counts"] == {}


def test_different_signatures_different_value_without_known_disjointness_needs_review(scenario):
    db, ws_id, subject_id, concept_id, version_id = scenario
    _make_fact(db, version_id, subject_id, concept_id, {"type": "scalar", "value": 22, "unit": "degC"}, _complete("growing_system=under_cover"))
    _make_fact(db, version_id, subject_id, concept_id, {"type": "scalar", "value": 18, "unit": "degC"}, _complete("growing_system=open_field"))

    result = compare_facts(subject_id, concept_id)
    assert result["classification_counts"] == {"needs_review": 2}


def test_different_signatures_with_explicit_disjoint_decision_becomes_conditional_variants(scenario):
    db, ws_id, subject_id, concept_id, version_id = scenario
    _make_fact(db, version_id, subject_id, concept_id, {"type": "scalar", "value": 80, "unit": "cm"}, _complete("variety_earliness=early"))
    _make_fact(db, version_id, subject_id, concept_id, {"type": "scalar", "value": 100, "unit": "cm"}, _complete("variety_earliness=late"))
    db.add(
        Decision(
            task_id=None,
            decision_type="mark_conditions_disjoint",
            payload_json={"pair": ["variety_earliness=early", "variety_earliness=late"]},
            decided_by="redaktor",
        )
    )
    db.commit()

    result = compare_facts(subject_id, concept_id)
    assert result["classification_counts"] == {"conditional_variants": 2}

    group = db.query(ConflictGroup).filter_by(comparison_run_id=result["comparison_run_id"]).one()
    assert group.status == "resolved"  # rozlaczne warianty nie wymagaja decyzji
