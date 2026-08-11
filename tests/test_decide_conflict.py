"""decide() nie obslugiwal task_type='conflict_review' (dziura z Etapu B) -
bez tej naprawy redaktor w GUI nie mialby zadnego przycisku do rozstrzygniecia
konfliktu miedzy faktami. Wzorzec fixture identyczny z tests/test_compare.py,
bo conflict_group/review_task trzeba realnie wyprodukowac przez compare_facts,
nie spreparowac na sztywno."""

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
from app.extraction.decisions import decide


@pytest.fixture
def scenario():
    db = SessionLocal()
    ws = Workspace(name="pytest-tmp-decide-conflict")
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

    yield db, subject.id, concept.id, version.id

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


def _make_fact(db, version_id, subject_id, concept_id, value_json, conditions_json):
    statement = SourceStatement(
        source_version_id=version_id, statement_kind="descriptive_fact", assertion_mode="is",
        text="t", conditions_json=conditions_json, status="approved",
    )
    db.add(statement)
    db.commit()
    fact = Fact(
        source_statement_id=statement.id, subject_id=subject_id, concept_id=concept_id,
        original_value_json=value_json, conditions_json=conditions_json, status="approved",
    )
    db.add(fact)
    db.commit()
    return fact


NOT_STATED = {"context_state": "not_stated", "items": []}


def _complete(sig: str):
    return {"context_state": "complete", "context_signature": sig, "items": []}


def _real_conflict_group(db, subject_id, concept_id, version_id):
    fact_a = _make_fact(db, version_id, subject_id, concept_id, {"type": "range", "min": 40.0, "max": 60.0, "unit": "cm"}, NOT_STATED)
    fact_b = _make_fact(db, version_id, subject_id, concept_id, {"type": "range", "min": 40.0, "max": 50.0, "unit": "cm"}, NOT_STATED)
    result = compare_facts(subject_id, concept_id)
    group = db.query(ConflictGroup).filter_by(comparison_run_id=result["comparison_run_id"]).one()
    task = db.query(ReviewTask).filter_by(task_type="conflict_review", target_id=group.id).one()
    return fact_a, fact_b, group, task


def test_reject_conflict_review_dismisses_without_changing_facts(scenario):
    db, subject_id, concept_id, version_id = scenario
    fact_a, fact_b, group, task = _real_conflict_group(db, subject_id, concept_id, version_id)

    summary = decide(task.id, "reject", decided_by="tester")

    db.refresh(group)
    db.refresh(task)
    db.refresh(fact_a)
    db.refresh(fact_b)
    assert group.status == "resolved"
    assert task.status == "resolved"
    assert fact_a.status == "approved"
    assert fact_b.status == "approved"
    assert "odrzucone" in summary

    decision = db.query(Decision).filter_by(task_id=task.id).one()
    assert decision.decision_type == "dismiss_conflict_review"
    assert decision.decided_by == "tester"


def test_approve_conflict_review_with_keep_fact_id_resolves_real_conflict(scenario):
    db, subject_id, concept_id, version_id = scenario
    fact_a, fact_b, group, task = _real_conflict_group(db, subject_id, concept_id, version_id)

    decide(task.id, "approve", keep_fact_id=fact_a.id, decided_by="tester")

    db.refresh(group)
    db.refresh(task)
    db.refresh(fact_a)
    db.refresh(fact_b)
    assert group.status == "resolved"
    assert task.status == "resolved"
    assert fact_a.status == "approved"
    assert fact_b.status == "rejected"

    decision = db.query(Decision).filter_by(task_id=task.id).one()
    assert decision.decision_type == "resolve_conflict_keep_fact"
    assert decision.payload_json["keep_fact_id"] == fact_a.id


def test_keep_fact_id_must_be_member_of_conflict_group(scenario):
    db, subject_id, concept_id, version_id = scenario
    _fact_a, _fact_b, _group, task = _real_conflict_group(db, subject_id, concept_id, version_id)

    with pytest.raises(ValueError, match="nie jest czlonkiem"):
        decide(task.id, "approve", keep_fact_id=999999)


def test_approve_without_keep_fact_id_or_disjoint_pair_raises(scenario):
    db, subject_id, concept_id, version_id = scenario
    _fact_a, _fact_b, _group, task = _real_conflict_group(db, subject_id, concept_id, version_id)

    with pytest.raises(ValueError, match="keep_fact_id albo disjoint_pair"):
        decide(task.id, "approve")


def test_approve_with_disjoint_pair_marks_conditions_disjoint_and_affects_next_comparison(scenario):
    # para musi byc unikalna dla tego testu - tests/test_compare.py zapisuje
    # globalna Decision(mark_conditions_disjoint) z task_id=None dla
    # "variety_earliness=early/late" i nigdy jej nie czysci (nie nasz problem
    # do naprawienia tutaj), wiec uzycie tej samej pary dawaloby false-positive
    # "conditional_variants" juz PRZED decyzja w tym tescie.
    db, subject_id, concept_id, version_id = scenario
    _make_fact(db, version_id, subject_id, concept_id, {"type": "scalar", "value": 80, "unit": "cm"}, _complete("pytest_disjoint_dim=val_a"))
    _make_fact(db, version_id, subject_id, concept_id, {"type": "scalar", "value": 100, "unit": "cm"}, _complete("pytest_disjoint_dim=val_b"))
    result = compare_facts(subject_id, concept_id)
    assert result["classification_counts"] == {"needs_review": 2}
    group = db.query(ConflictGroup).filter_by(comparison_run_id=result["comparison_run_id"]).one()
    task = db.query(ReviewTask).filter_by(task_type="conflict_review", target_id=group.id).one()

    pair = ("pytest_disjoint_dim=val_a", "pytest_disjoint_dim=val_b")
    summary = decide(task.id, "approve", disjoint_pair=pair, decided_by="tester")

    db.refresh(group)
    db.refresh(task)
    assert group.status == "resolved"
    assert task.status == "resolved"
    assert "rozlaczne" in summary

    decision = db.query(Decision).filter_by(task_id=task.id).one()
    assert decision.decision_type == "mark_conditions_disjoint"
    assert decision.payload_json["pair"] == list(pair)

    # przy nastepnym porownaniu ta sama para faktow staje sie conditional_variants
    # (decision.task_id nie jest None, wiec fixture 'scenario' juz go usunie
    # przez task_ids w teardown - w przeciwienstwie do test_compare.py, gdzie
    # analogiczna decyzja z task_id=None nigdy nie jest czyszczona)
    result_2 = compare_facts(subject_id, concept_id)
    assert result_2["classification_counts"] == {"conditional_variants": 2}
