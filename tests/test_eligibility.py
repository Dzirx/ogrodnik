import pytest

from app.db.base import SessionLocal
from app.db.models import (
    ComparisonRun,
    Concept,
    ConflictGroup,
    ConflictMember,
    Fact,
    Source,
    SourceStatement,
    SourceVersion,
    Subject,
    Workspace,
)
from app.generation.eligibility import eligible_facts

NOT_STATED = {"context_state": "not_stated", "items": []}


@pytest.fixture
def scenario():
    db = SessionLocal()
    ws = Workspace(name="pytest-tmp-eligibility")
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


def _make_fact(db, version_id, subject_id, concept_id, status="approved", conditions_json=None):
    conditions_json = conditions_json or NOT_STATED
    statement = SourceStatement(
        source_version_id=version_id, statement_kind="descriptive_fact", assertion_mode="is",
        text="t", conditions_json=conditions_json, status=status,
    )
    db.add(statement)
    db.commit()
    fact = Fact(
        source_statement_id=statement.id, subject_id=subject_id, concept_id=concept_id,
        original_value_json={"type": "scalar", "value": 1, "unit": None}, conditions_json=conditions_json, status=status,
    )
    db.add(fact)
    db.commit()
    return fact


def test_approved_fact_without_conflict_is_eligible(scenario):
    db, ws_id, subject_id, concept_id, version_id = scenario
    fact = _make_fact(db, version_id, subject_id, concept_id)

    result = eligible_facts(db, subject_id, concept_id)

    assert [f.id for f in result] == [fact.id]


def test_pending_review_fact_is_not_eligible(scenario):
    db, ws_id, subject_id, concept_id, version_id = scenario
    _make_fact(db, version_id, subject_id, concept_id, status="pending_review")

    assert eligible_facts(db, subject_id, concept_id) == []


def test_fact_in_open_conflict_group_is_not_eligible(scenario):
    db, ws_id, subject_id, concept_id, version_id = scenario
    fact = _make_fact(db, version_id, subject_id, concept_id)

    run = ComparisonRun(subject_id=subject_id, concept_id=concept_id, algorithm_version="test")
    db.add(run)
    db.flush()
    group = ConflictGroup(
        comparison_run_id=run.id, subject_id=subject_id, concept_id=concept_id,
        classification="real_conflict", context_state="complete", status="open",
    )
    db.add(group)
    db.flush()
    db.add(ConflictMember(conflict_group_id=group.id, fact_id=fact.id))
    db.commit()

    assert eligible_facts(db, subject_id, concept_id) == []


def test_fact_in_resolved_conflict_group_is_eligible(scenario):
    db, ws_id, subject_id, concept_id, version_id = scenario
    fact = _make_fact(db, version_id, subject_id, concept_id)

    run = ComparisonRun(subject_id=subject_id, concept_id=concept_id, algorithm_version="test")
    db.add(run)
    db.flush()
    group = ConflictGroup(
        comparison_run_id=run.id, subject_id=subject_id, concept_id=concept_id,
        classification="same_value", context_state="complete", status="resolved",
    )
    db.add(group)
    db.flush()
    db.add(ConflictMember(conflict_group_id=group.id, fact_id=fact.id))
    db.commit()

    assert [f.id for f in eligible_facts(db, subject_id, concept_id)] == [fact.id]


def test_fact_with_candidate_concept_is_not_eligible(scenario):
    db, ws_id, subject_id, concept_id, version_id = scenario
    concept = db.get(Concept, concept_id)
    concept.status = "candidate"
    db.commit()
    _make_fact(db, version_id, subject_id, concept_id)

    assert eligible_facts(db, subject_id, concept_id) == []


def test_fact_with_unknown_condition_context_is_not_eligible(scenario):
    db, ws_id, subject_id, concept_id, version_id = scenario
    unknown = {
        "context_state": "unknown",
        "items": [{"dimension": "growing_system", "value": None, "raw_text": "cos niejasnego", "mapping_status": "unmapped"}],
    }
    _make_fact(db, version_id, subject_id, concept_id, conditions_json=unknown)

    assert eligible_facts(db, subject_id, concept_id) == []


def test_fact_with_complete_condition_context_is_eligible(scenario):
    db, ws_id, subject_id, concept_id, version_id = scenario
    complete = {
        "context_state": "complete",
        "context_signature": "growing_system=under_cover",
        "items": [{"dimension": "growing_system", "value": "under_cover", "raw_text": "pod oslonami", "mapping_status": "mapped"}],
    }
    fact = _make_fact(db, version_id, subject_id, concept_id, conditions_json=complete)

    assert [f.id for f in eligible_facts(db, subject_id, concept_id)] == [fact.id]
