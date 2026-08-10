import pytest

from app.db.base import SessionLocal
from app.db.models import (
    ConditionAlias,
    ConditionDimension,
    ConditionValue,
    Decision,
    Evidence,
    Fact,
    FactEvidence,
    ReviewTask,
    Source,
    SourceBlock,
    SourceStatement,
    SourceVersion,
    Workspace,
)
from app.extraction.decisions import approve_fact, backfill_evidence_status, decide, list_review_tasks


@pytest.fixture
def workspace():
    db = SessionLocal()
    ws = Workspace(name="pytest-tmp-decisions")
    db.add(ws)
    db.commit()

    yield db, ws.id

    db.commit()  # flush zmian z decide() (inna sesja) przed czyszczeniem

    dim_ids = [d.id for d in db.query(ConditionDimension).filter_by(workspace_id=ws.id).all()]
    value_ids = [v.id for d in dim_ids for v in db.query(ConditionValue).filter_by(dimension_id=d).all()]
    condition_task_ids = [
        t.id
        for t in db.query(ReviewTask)
        .filter(ReviewTask.target_type == "condition_value", ReviewTask.target_id.in_(value_ids))
        .all()
    ]

    sources = db.query(Source).filter_by(workspace_id=ws.id).all()
    version_ids = [v.id for s in sources for v in db.query(SourceVersion).filter_by(source_id=s.id).all()]
    statement_ids = [
        st.id for vid in version_ids for st in db.query(SourceStatement).filter_by(source_version_id=vid).all()
    ]
    fact_ids = [f.id for sid in statement_ids for f in db.query(Fact).filter_by(source_statement_id=sid).all()]
    remaining_statements = db.query(SourceStatement).filter(SourceStatement.id.in_(statement_ids)).all()
    evidence_ids = [st.evidence_id for st in remaining_statements if st.evidence_id]
    block_ids = [
        e.source_block_id for e in db.query(Evidence).filter(Evidence.id.in_(evidence_ids)).all()
    ]
    statement_task_ids = [
        t.id
        for t in db.query(ReviewTask)
        .filter(ReviewTask.target_type == "source_statement", ReviewTask.target_id.in_(statement_ids))
        .all()
    ]

    # Decision.task_id ma FK do review_tasks - musi zniknac PRZED ReviewTask.
    db.query(Decision).filter(Decision.task_id.in_(condition_task_ids + statement_task_ids)).delete(
        synchronize_session=False
    )
    db.query(ConditionAlias).filter(ConditionAlias.value_id.in_(value_ids)).delete(synchronize_session=False)
    db.query(ReviewTask).filter(ReviewTask.id.in_(condition_task_ids)).delete(synchronize_session=False)
    db.query(ConditionValue).filter(ConditionValue.id.in_(value_ids)).delete(synchronize_session=False)
    db.query(ConditionDimension).filter(ConditionDimension.id.in_(dim_ids)).delete(synchronize_session=False)

    db.query(ReviewTask).filter(ReviewTask.id.in_(statement_task_ids)).delete(synchronize_session=False)
    db.query(FactEvidence).filter(FactEvidence.fact_id.in_(fact_ids)).delete(synchronize_session=False)
    db.query(Fact).filter(Fact.id.in_(fact_ids)).delete(synchronize_session=False)
    db.query(SourceStatement).filter(SourceStatement.id.in_(statement_ids)).delete(synchronize_session=False)
    db.query(Evidence).filter(Evidence.id.in_(evidence_ids)).delete(synchronize_session=False)
    db.query(SourceBlock).filter(SourceBlock.id.in_(block_ids)).delete(synchronize_session=False)
    db.query(SourceVersion).filter(SourceVersion.id.in_(version_ids)).delete(synchronize_session=False)
    db.query(Source).filter_by(workspace_id=ws.id).delete()
    db.query(Workspace).filter_by(id=ws.id).delete()
    db.commit()
    db.close()


def _make_source_statement_with_fact(db, workspace_id, statement_status="pending_review"):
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
        status=statement_status,
    )
    db.add(statement)
    db.commit()
    fact = Fact(
        source_statement_id=statement.id, original_value_json={"type": "scalar", "value": 1, "unit": None},
        conditions_json={"context_state": "not_stated", "items": []}, status=statement_status,
    )
    db.add(fact)
    db.commit()
    task = ReviewTask(task_type="extraction_review", target_type="source_statement", target_id=statement.id, question_json={"reason": "test"})
    db.add(task)
    db.commit()
    return statement, fact, task


def test_approve_extraction_review_cascades_to_fact(workspace):
    db, workspace_id = workspace
    statement, fact, task = _make_source_statement_with_fact(db, workspace_id)

    summary = decide(task.id, "approve", decided_by="tester")

    db.refresh(statement)
    db.refresh(fact)
    db.refresh(task)
    assert statement.status == "approved"
    assert fact.status == "approved"
    assert task.status == "resolved"
    assert task.resolved_at is not None
    assert "approved" in summary

    decision = db.query(Decision).filter_by(task_id=task.id).one()
    assert decision.decision_type == "approve_statement"
    assert decision.decided_by == "tester"

    evidence = db.get(Evidence, statement.evidence_id)
    assert evidence.evidence_status == "approved"


def test_reject_extraction_review_cascades_to_fact(workspace):
    db, workspace_id = workspace
    statement, fact, task = _make_source_statement_with_fact(db, workspace_id)

    decide(task.id, "reject")

    db.refresh(statement)
    db.refresh(fact)
    assert statement.status == "rejected"
    assert fact.status == "rejected"

    evidence = db.get(Evidence, statement.evidence_id)
    assert evidence.evidence_status == "draft"


def test_approve_fact_sets_primary_evidence_approved(workspace):
    db, workspace_id = workspace
    statement, fact, _task = _make_source_statement_with_fact(db, workspace_id, statement_status="candidate")
    db.add(FactEvidence(fact_id=fact.id, evidence_id=statement.evidence_id, role="primary"))
    db.commit()

    approve_fact(fact.id, decided_by="tester")

    db.refresh(fact)
    assert fact.status == "approved"
    evidence = db.get(Evidence, statement.evidence_id)
    assert evidence.evidence_status == "approved"


def test_backfill_evidence_status_fixes_already_approved_records(workspace):
    # backfill_evidence_status() dziala globalnie (jak w produkcyjnym CLI),
    # nie tylko na danych tego fixture - test sprawdza tylko wlasne dane,
    # ale przy okazji koryguje tez inne zatwierdzone rekordy w dev DB (co jest
    # pozadanym, idempotentnym efektem, nie skutkiem ubocznym do unikania).
    db, workspace_id = workspace
    statement, fact, _task = _make_source_statement_with_fact(db, workspace_id, statement_status="approved")
    db.add(FactEvidence(fact_id=fact.id, evidence_id=statement.evidence_id, role="primary"))
    db.commit()

    updated = backfill_evidence_status()

    assert updated >= 1
    evidence = db.get(Evidence, statement.evidence_id)
    assert evidence.evidence_status == "approved"


def test_cannot_decide_already_resolved_task(workspace):
    db, workspace_id = workspace
    _, _, task = _make_source_statement_with_fact(db, workspace_id)
    decide(task.id, "approve")

    with pytest.raises(ValueError, match="juz rozwiazany"):
        decide(task.id, "approve")


def test_invalid_action_raises():
    with pytest.raises(ValueError, match="nieznana akcja"):
        decide(1, "maybe")


def test_confirm_condition_value_as_new_creates_self_alias(workspace):
    db, workspace_id = workspace
    dimension = ConditionDimension(workspace_id=workspace_id, code="growing_system", label="x", status="approved")
    db.add(dimension)
    db.commit()
    candidate = ConditionValue(dimension_id=dimension.id, code="candidate:abc", label="w tunelu foliowym", status="candidate")
    db.add(candidate)
    db.commit()
    task = ReviewTask(task_type="condition_review", target_type="condition_value", target_id=candidate.id, question_json={"raw_text": "w tunelu foliowym", "dimension": "growing_system"})
    db.add(task)
    db.commit()

    decide(task.id, "approve")

    db.refresh(candidate)
    assert candidate.status == "approved"
    alias = db.query(ConditionAlias).filter_by(value_id=candidate.id, alias_text="w tunelu foliowym").one()
    assert alias.status == "approved"


def test_confirm_condition_value_with_merge_into_existing(workspace):
    db, workspace_id = workspace
    dimension = ConditionDimension(workspace_id=workspace_id, code="growing_system", label="x", status="approved")
    db.add(dimension)
    db.commit()
    existing = ConditionValue(dimension_id=dimension.id, code="under_cover", label="Pod oslonami", status="approved")
    db.add(existing)
    db.commit()
    candidate = ConditionValue(dimension_id=dimension.id, code="candidate:xyz", label="pod oslonkami", status="candidate")
    db.add(candidate)
    db.commit()
    task = ReviewTask(task_type="condition_review", target_type="condition_value", target_id=candidate.id, question_json={"raw_text": "pod oslonkami", "dimension": "growing_system"})
    db.add(task)
    db.commit()

    decide(task.id, "approve", merge_into="under_cover")

    db.refresh(candidate)
    assert candidate.status == "superseded"
    alias = db.query(ConditionAlias).filter_by(alias_text="pod oslonkami").one()
    assert alias.value_id == existing.id


def test_reject_condition_value(workspace):
    db, workspace_id = workspace
    dimension = ConditionDimension(workspace_id=workspace_id, code="growing_system", label="x", status="approved")
    db.add(dimension)
    db.commit()
    candidate = ConditionValue(dimension_id=dimension.id, code="candidate:noise", label="fraza bez sensu", status="candidate")
    db.add(candidate)
    db.commit()
    task = ReviewTask(task_type="condition_review", target_type="condition_value", target_id=candidate.id, question_json={"raw_text": "fraza bez sensu", "dimension": "growing_system"})
    db.add(task)
    db.commit()

    decide(task.id, "reject")

    db.refresh(candidate)
    assert candidate.status == "rejected"
    assert db.query(ConditionAlias).filter_by(value_id=candidate.id).count() == 0


def test_list_review_tasks_filters_by_type_and_status(workspace):
    # limit duzy, bo w dev DB juz sa setki prawdziwych extraction_review z
    # rzeczywistych ekstrakcji - domyslny limit CLI (20, najstarsze najpierw)
    # nigdy nie dosiegnie nowo utworzonego zadania z wysokim id.
    db, workspace_id = workspace
    _, _, task = _make_source_statement_with_fact(db, workspace_id)

    open_tasks = list_review_tasks(task_type="extraction_review", status="open", limit=100_000)
    assert any(t["id"] == task.id for t in open_tasks)

    decide(task.id, "approve")

    open_tasks_after = list_review_tasks(task_type="extraction_review", status="open", limit=100_000)
    assert not any(t["id"] == task.id for t in open_tasks_after)
    resolved_tasks = list_review_tasks(task_type="extraction_review", status="resolved", limit=100_000)
    assert any(t["id"] == task.id for t in resolved_tasks)
