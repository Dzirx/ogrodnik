import pytest

from app.db.base import SessionLocal
from app.db.models import (
    ComparisonRun,
    ConditionAlias,
    ConditionDimension,
    ConditionValue,
    Concept,
    ConceptAlias,
    ConflictGroup,
    ConflictMember,
    Decision,
    Evidence,
    Fact,
    FactEvidence,
    ReviewTask,
    Source,
    SourceBlock,
    SourceStatement,
    SourceVersion,
    Subject,
    Workspace,
)
from app.extraction.conditions import _candidate_code
from app.extraction.decisions import (
    approve_fact,
    auto_approve_facts_with_verified_number,
    auto_approve_pending_concepts,
    auto_approve_pending_condition_values,
    auto_approve_qualitative_statements,
    auto_approve_text_value_facts,
    backfill_concept_review_tasks,
    backfill_evidence_status,
    decide,
    list_review_tasks,
)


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

    # Concept moze byc "target" scalenia (merge_into) - wtedy nie jest juz
    # koniecznie polaczony z tym workspace przez Fact/Source, ale nadal ma
    # workspace_id == ws.id, wiec ten query go i tak znajdzie.
    concept_ids = [c.id for c in db.query(Concept).filter_by(workspace_id=ws.id).all()]
    concept_task_ids = [
        t.id
        for t in db.query(ReviewTask)
        .filter(ReviewTask.target_type == "concept", ReviewTask.target_id.in_(concept_ids))
        .all()
    ]

    # Decision.task_id ma FK do review_tasks - musi zniknac PRZED ReviewTask.
    db.query(Decision).filter(
        Decision.task_id.in_(condition_task_ids + statement_task_ids + concept_task_ids)
    ).delete(synchronize_session=False)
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

    db.query(ReviewTask).filter(ReviewTask.id.in_(concept_task_ids)).delete(synchronize_session=False)
    db.query(ConceptAlias).filter(ConceptAlias.concept_id.in_(concept_ids)).delete(synchronize_session=False)
    db.query(Concept).filter_by(workspace_id=ws.id).delete(synchronize_session=False)  # Fact usuniety wyzej, bezpiecznie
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


def _make_candidate_concept(db, workspace_id, code, fact_status=None):
    """Concept candidate + jego concept_review task, opcjonalnie z powiazanym
    Fact (przez minimalny lancuch Source/SourceVersion/SourceStatement, wzorem
    _make_source_statement_with_fact) - do testow _decide_concept."""
    concept = Concept(workspace_id=workspace_id, code=code, label=code, data_type="text", status="candidate")
    db.add(concept)
    db.commit()
    task = ReviewTask(
        task_type="concept_review", target_type="concept", target_id=concept.id,
        question_json={"label": concept.label},
    )
    db.add(task)
    db.commit()

    fact = None
    if fact_status is not None:
        source = Source(workspace_id=workspace_id, kind="pdf_book", title="T", source_role="poradnik", rights_status="confirmed")
        db.add(source)
        db.commit()
        version = SourceVersion(source_id=source.id, sha256="x", object_key="unused")
        db.add(version)
        db.commit()
        statement = SourceStatement(
            source_version_id=version.id, statement_kind="descriptive_fact", assertion_mode="is",
            text="t", conditions_json={"context_state": "not_stated", "items": []}, status=fact_status,
        )
        db.add(statement)
        db.commit()
        fact = Fact(
            source_statement_id=statement.id, concept_id=concept.id,
            original_value_json={"type": "scalar", "value": 1, "unit": None},
            conditions_json={"context_state": "not_stated", "items": []}, status=fact_status,
        )
        db.add(fact)
        db.commit()
    return concept, task, fact


def test_approve_concept_review_as_new_creates_self_alias_and_sets_data_type(workspace):
    db, workspace_id = workspace
    concept, task, fact = _make_candidate_concept(db, workspace_id, "masa_owocow", fact_status="approved")

    summary = decide(task.id, "approve", concept_data_type="numeric", decided_by="tester")

    db.refresh(concept)
    db.refresh(task)
    assert concept.status == "approved"
    assert concept.data_type == "numeric"
    assert task.status == "resolved"
    assert "approved" in summary

    alias = db.query(ConceptAlias).filter_by(concept_id=concept.id, alias_text=concept.label).one()
    assert alias.status == "approved"
    decision = db.query(Decision).filter_by(task_id=task.id).one()
    assert decision.decision_type == "approve_concept"
    assert decision.decided_by == "tester"


def test_approve_concept_review_with_merge_into_repoints_facts_and_supersedes_candidate(workspace):
    db, workspace_id = workspace
    target, _target_task, _ = _make_candidate_concept(db, workspace_id, "czas_dojrzewania")
    target.status = "approved"
    db.commit()
    candidate, task, fact = _make_candidate_concept(db, workspace_id, "czas_do_dojrzewania", fact_status="approved")

    decide(task.id, "approve", merge_into="czas_dojrzewania", decided_by="tester")

    db.refresh(candidate)
    db.refresh(task)
    db.refresh(fact)
    assert candidate.status == "superseded"
    assert task.status == "resolved"
    assert fact.concept_id == target.id  # przepisane - inaczej fakt zostalby osierocony na zawsze

    alias = db.query(ConceptAlias).filter_by(concept_id=target.id, alias_text=candidate.label).one()
    assert alias.status == "approved"
    decision = db.query(Decision).filter_by(task_id=task.id).one()
    assert decision.decision_type == "merge_concept_alias"
    assert decision.payload_json["moved_fact_count"] == 1


def test_approve_concept_review_merge_into_candidate_target_promotes_target(workspace):
    """Domkniecie dziury analogicznej do tej w _decide_condition (target
    nigdy tam nie jest promowany przy merge) - tu target rowniez candidate
    zostaje automatycznie approved + jego task rozwiazany w tej samej
    decyzji."""
    db, workspace_id = workspace
    target, target_task, _ = _make_candidate_concept(db, workspace_id, "czas_dojrzewania")
    candidate, task, _ = _make_candidate_concept(db, workspace_id, "czas_do_dojrzewania")

    decide(task.id, "approve", merge_into="czas_dojrzewania", decided_by="tester")

    db.refresh(target)
    db.refresh(target_task)
    assert target.status == "approved"
    assert target_task.status == "resolved"
    decision = db.query(Decision).filter_by(task_id=target_task.id).one()
    assert decision.decision_type == "approve_concept_via_merge"


def test_reject_concept_review(workspace):
    db, workspace_id = workspace
    concept, task, _ = _make_candidate_concept(db, workspace_id, "aksamitki")

    decide(task.id, "reject")

    db.refresh(concept)
    db.refresh(task)
    assert concept.status == "rejected"
    assert task.status == "resolved"
    assert db.query(ConceptAlias).filter_by(concept_id=concept.id).count() == 0


def test_backfill_concept_review_tasks_respects_min_fact_count_and_is_idempotent(workspace):
    # dziala globalnie (jak backfill_evidence_status) - test sprawdza tylko wlasne dane
    db, workspace_id = workspace
    empty_concept = Concept(workspace_id=workspace_id, code="balast_test", label="balast", data_type="text", status="candidate")
    db.add(empty_concept)
    db.commit()
    concept_with_fact, _existing_task, _fact = _make_candidate_concept(db, workspace_id, "z_faktem_test", fact_status="candidate")
    # usun task stworzony przez _resolve_concept-owy wzorzec pomocnika, zeby
    # sprawdzic ze backfill go SAM odtworzy (idempotentnosc wzgledem stanu "brak taska")
    db.query(ReviewTask).filter_by(target_type="concept", target_id=concept_with_fact.id).delete()
    db.commit()

    result = backfill_concept_review_tasks(min_fact_count=1)

    task_empty = db.query(ReviewTask).filter_by(task_type="concept_review", target_type="concept", target_id=empty_concept.id).one_or_none()
    task_with_fact = db.query(ReviewTask).filter_by(task_type="concept_review", target_type="concept", target_id=concept_with_fact.id).one_or_none()
    assert task_empty is None  # min_fact_count=1 pomija pusty koncept
    assert task_with_fact is not None
    assert task_with_fact.priority == 1
    assert result["created"] >= 1

    backfill_concept_review_tasks(min_fact_count=1)
    assert db.query(ReviewTask).filter_by(task_type="concept_review", target_type="concept", target_id=concept_with_fact.id).count() == 1


def test_auto_approve_pending_concepts_approves_and_resolves_task(workspace):
    db, workspace_id = workspace
    concept, task, _ = _make_candidate_concept(db, workspace_id, "test_auto_approve_koncept")

    updated = auto_approve_pending_concepts()

    assert updated >= 1
    db.refresh(concept)
    db.refresh(task)
    assert concept.status == "approved"
    assert task.status == "resolved"
    decision = db.query(Decision).filter_by(task_id=task.id).one()
    assert decision.decision_type == "auto_approve_pending_concept"
    assert decision.decided_by == "system"


def test_auto_approve_pending_concepts_approves_concept_without_any_fact(workspace):
    # decyzja produktowa 2026-08-13: kategoryzacja pojec oddana AI - pusty
    # koncept (bez faktow) nie jest juz traktowany inaczej niz z faktami
    # (kontrast z backfill_concept_review_tasks/min_fact_count powyzej, ktory
    # rozdzielal "Krok A"/"Krok B" - ten rozdzial przestal miec sens, bo nie ma
    # juz recznej weryfikacji, ktora trzeba by priorytetyzowac).
    db, workspace_id = workspace
    empty_concept = Concept(
        workspace_id=workspace_id, code="balast_auto_approve_test", label="balast", data_type="text", status="candidate"
    )
    db.add(empty_concept)
    db.commit()

    auto_approve_pending_concepts()

    db.refresh(empty_concept)
    assert empty_concept.status == "approved"


def _make_candidate_condition_value(
    db, workspace_id, raw_text, dimension_code="test_growing_system", dimension_status="approved"
):
    """ConditionDimension + ConditionValue(candidate) + condition_review task
    + SourceStatement z conditions_json context_state='unknown' odwolujacym
    sie do tej wartosci (wzorem _make_candidate_concept) - do testow
    auto_approve_pending_condition_values. Kod wartosci musi zgadzac sie z
    _candidate_code (ten sam hash, ktory resolve_conditions policzy przy
    ponownym rozwiazaniu), inaczej re-run stworzylby drugi, niezalezny
    wiersz zamiast dopasowac ten istniejacy."""
    dimension = ConditionDimension(workspace_id=workspace_id, code=dimension_code, label=dimension_code, status=dimension_status)
    db.add(dimension)
    db.commit()
    value = ConditionValue(
        dimension_id=dimension.id, code=_candidate_code(raw_text.strip().lower()), label=raw_text, status="candidate"
    )
    db.add(value)
    db.commit()
    task = ReviewTask(
        task_type="condition_review", target_type="condition_value", target_id=value.id,
        question_json={"dimension": dimension.code, "raw_text": raw_text},
    )
    db.add(task)
    db.commit()

    source = Source(workspace_id=workspace_id, kind="pdf_book", title="T", source_role="poradnik", rights_status="confirmed")
    db.add(source)
    db.commit()
    version = SourceVersion(source_id=source.id, sha256="x", object_key="unused")
    db.add(version)
    db.commit()
    statement = SourceStatement(
        source_version_id=version.id, statement_kind="descriptive_fact", assertion_mode="is",
        text="t", status="pending_review",
        conditions_json={
            "context_state": "unknown",
            "items": [{"dimension": dimension.code, "value": None, "raw_text": raw_text, "mapping_status": "unmapped"}],
        },
    )
    db.add(statement)
    db.commit()
    return dimension, value, task, statement


def test_auto_approve_pending_condition_values_approves_value_and_reresolves_statement(workspace):
    db, workspace_id = workspace
    dimension, value, task, statement = _make_candidate_condition_value(db, workspace_id, "pod nowa fraza testowa")

    result = auto_approve_pending_condition_values()

    assert result["approved_values"] >= 1
    assert result["reresolved_statements"] >= 1
    db.refresh(value)
    db.refresh(task)
    db.refresh(statement)
    assert value.status == "approved"
    assert task.status == "resolved"
    assert statement.conditions_json["context_state"] == "complete"
    assert statement.conditions_json["items"][0]["mapping_status"] == "mapped"
    decision = db.query(Decision).filter_by(task_id=task.id).one()
    assert decision.decision_type == "auto_approve_pending_condition_value"
    assert decision.decided_by == "system"


def test_auto_approve_pending_condition_values_skips_value_under_candidate_dimension(workspace):
    """Wymiar sam jest jeszcze candidate (jak po utworzeniu przez "new:") -
    wartosc pod nim NIE jest dotykana, mimo ze technicznie nie ma liczby -
    to swiadome ograniczenie zakresu (sprzatanie 27 wymiarow to osobna
    decyzja, patrz docs/plans), nie efekt uboczny do naprawienia."""
    db, workspace_id = workspace
    dimension, value, task, statement = _make_candidate_condition_value(
        db, workspace_id, "fraza pod niezatwierdzonym wymiarem",
        dimension_code="test_candidate_dimension", dimension_status="candidate",
    )

    auto_approve_pending_condition_values()

    db.refresh(value)
    db.refresh(task)
    db.refresh(statement)
    assert value.status == "candidate"
    assert task.status == "open"
    assert statement.conditions_json["context_state"] == "unknown"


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


def _make_qualitative_statement(db, workspace_id, text, context_state, status="pending_review", with_open_task=True):
    """Statement bez liczby w cytacie i BEZ powiazanego Fact - w produkcji
    taki nigdy nie ma Fact, dlatego nie reuzywamy _make_source_statement_with_fact
    (ktory ma zahardkodowany text="tekst" i zawsze tworzy Fact)."""
    source = Source(workspace_id=workspace_id, kind="pdf_book", title="T", source_role="poradnik", rights_status="confirmed")
    db.add(source)
    db.commit()
    version = SourceVersion(source_id=source.id, sha256="x", object_key="unused")
    db.add(version)
    db.commit()
    block = SourceBlock(section_id=None, sequence_no=0, block_type="paragraph", text=text, heading_path_json=[])
    db.add(block)
    db.commit()
    evidence = Evidence(source_block_id=block.id, quote_text=text, start_offset=0, end_offset=0, locator_json={}, evidence_status="draft")
    db.add(evidence)
    db.commit()
    statement = SourceStatement(
        source_version_id=version.id, statement_kind="descriptive_fact", assertion_mode="is",
        text=text, evidence_id=evidence.id, conditions_json={"context_state": context_state, "items": []},
        status=status,
    )
    db.add(statement)
    db.commit()
    task = None
    if with_open_task:
        task = ReviewTask(task_type="extraction_review", target_type="source_statement", target_id=statement.id, question_json={"reason": "test"})
        db.add(task)
        db.commit()
    return statement, task


def test_auto_approve_qualitative_statements_approves_statement_without_digit(workspace):
    db, workspace_id = workspace
    statement, task = _make_qualitative_statement(db, workspace_id, "Nieco starsze rosliny potrzebuja wiecej skladnikow", "not_stated")

    updated = auto_approve_qualitative_statements()

    assert updated >= 1
    db.refresh(statement)
    db.refresh(task)
    assert statement.status == "approved"
    assert statement.review_reason is None
    assert task.status == "resolved"
    evidence = db.get(Evidence, statement.evidence_id)
    assert evidence.evidence_status == "approved"
    decision = db.query(Decision).filter_by(task_id=task.id).one()
    assert decision.decision_type == "auto_approve_qualitative_statement"


def test_auto_approve_qualitative_statements_skips_unresolved_condition(workspace):
    db, workspace_id = workspace
    statement, task = _make_qualitative_statement(db, workspace_id, "Zalecane pod pewnym nieznanym warunkiem", "unknown")

    auto_approve_qualitative_statements()

    db.refresh(statement)
    db.refresh(task)
    assert statement.status == "pending_review"
    assert task.status == "open"


def test_auto_approve_qualitative_statements_skips_statement_with_digit(workspace):
    db, workspace_id = workspace
    statement, task = _make_qualitative_statement(db, workspace_id, "Optymalne podloze ma pH 6,0-6,5.", "not_stated")

    auto_approve_qualitative_statements()

    db.refresh(statement)
    db.refresh(task)
    assert statement.status == "pending_review"
    assert task.status == "open"


def _make_numeric_fact(
    db,
    workspace_id,
    value_json,
    canonical_unit,
    status="pending_review",
    review_reason="evidence_quote nie jest cytatem z biezacego bloku",
):
    """Fakt Z LICZBA (original_value_json typu scalar/range/ratio), z
    powiazanym Concept (do sprawdzenia jednostki) i otwartym ReviewTask -
    inaczej niz _make_source_statement_with_fact, ktory ma zahardkodowany
    original_value_json bez mozliwosci ustawienia jednostki/typu do testu."""
    concept = Concept(workspace_id=workspace_id, code="test_numeric_concept", label="Test", data_type="numeric", canonical_unit=canonical_unit, status="approved")
    db.add(concept)
    db.commit()
    source = Source(workspace_id=workspace_id, kind="pdf_book", title="T", source_role="poradnik", rights_status="confirmed")
    db.add(source)
    db.commit()
    version = SourceVersion(source_id=source.id, sha256="x", object_key="unused")
    db.add(version)
    db.commit()
    block = SourceBlock(section_id=None, sequence_no=0, block_type="paragraph", text="tekst", heading_path_json=[])
    db.add(block)
    db.commit()
    evidence = Evidence(source_block_id=block.id, quote_text="cytat ktory nie zgadza sie z blokiem", start_offset=0, end_offset=0, locator_json={}, evidence_status="draft")
    db.add(evidence)
    db.commit()
    statement = SourceStatement(
        source_version_id=version.id, statement_kind="descriptive_fact", assertion_mode="is",
        text="cytat ktory nie zgadza sie z blokiem", evidence_id=evidence.id,
        conditions_json={"context_state": "not_stated", "items": []}, status=status,
        review_reason=review_reason,
    )
    db.add(statement)
    db.commit()
    fact = Fact(
        source_statement_id=statement.id, concept_id=concept.id, original_value_json=value_json,
        conditions_json={"context_state": "not_stated", "items": []}, status=status,
        review_reason=review_reason,
    )
    db.add(fact)
    db.commit()
    db.add(FactEvidence(fact_id=fact.id, evidence_id=evidence.id, role="primary"))
    db.commit()
    task = ReviewTask(task_type="extraction_review", target_type="source_statement", target_id=statement.id, question_json={"reason": "test"})
    db.add(task)
    db.commit()
    return statement, fact, task


def test_auto_approve_facts_with_verified_number_approves_matching_unit(workspace):
    db, workspace_id = workspace
    statement, fact, task = _make_numeric_fact(
        db, workspace_id, {"type": "range", "min": 22.0, "max": 28.0, "unit": "degC"}, canonical_unit="degC",
    )

    updated = auto_approve_facts_with_verified_number()

    assert updated >= 1
    db.refresh(statement)
    db.refresh(fact)
    db.refresh(task)
    assert statement.status == "approved"
    assert fact.status == "approved"
    assert task.status == "resolved"
    evidence = db.get(Evidence, statement.evidence_id)
    assert evidence.evidence_status == "approved"
    decision = db.query(Decision).filter_by(task_id=task.id).one()
    assert decision.decision_type == "auto_approve_fact_verified_number"


def test_auto_approve_facts_with_verified_number_skips_unit_mismatch(workspace):
    db, workspace_id = workspace
    statement, fact, task = _make_numeric_fact(
        db, workspace_id, {"type": "range", "min": 2.0, "max": 3.0, "unit": "mm"}, canonical_unit="degC",
    )

    auto_approve_facts_with_verified_number()

    db.refresh(statement)
    db.refresh(fact)
    assert statement.status == "pending_review"
    assert fact.status == "pending_review"


def test_auto_approve_facts_with_verified_number_skips_text_value(workspace):
    db, workspace_id = workspace
    statement, fact, task = _make_numeric_fact(
        db, workspace_id, {"type": "text", "value": "ziemia ogrodowa"}, canonical_unit=None,
    )

    auto_approve_facts_with_verified_number()

    db.refresh(statement)
    db.refresh(fact)
    assert statement.status == "pending_review"
    assert fact.status == "pending_review"


def test_auto_approve_text_value_facts_approves_text_value(workspace):
    """Dopelnienie auto_approve_facts_with_verified_number - decyzja
    produktowa 2026-08-13: kontrola redaktora zostaje wylacznie dla liczb,
    fakty bez liczby (value_text) tez juz nie sa blokowane niezgodnym
    cytatem."""
    db, workspace_id = workspace
    statement, fact, task = _make_numeric_fact(
        db, workspace_id, {"type": "text", "value": "ziemia ogrodowa"}, canonical_unit=None,
    )

    updated = auto_approve_text_value_facts()

    assert updated >= 1
    db.refresh(statement)
    db.refresh(fact)
    db.refresh(task)
    assert statement.status == "approved"
    assert fact.status == "approved"
    assert task.status == "resolved"
    evidence = db.get(Evidence, statement.evidence_id)
    assert evidence.evidence_status == "approved"
    decision = db.query(Decision).filter_by(task_id=task.id).one()
    assert decision.decision_type == "auto_approve_text_value_fact"
    assert decision.decided_by == "system"


def test_auto_approve_text_value_facts_skips_genuine_unit_mismatch(workspace):
    """Filtr auto_approve_text_value_facts to review_reason zapisywany
    WYLACZNIE w branchu "idx is None" walidatora (patrz
    app/extraction/validate.py) - realny fakt liczbowy blokowany
    niezgodnoscia jednostki ma inny review_reason i nie moze byc tu
    zatwierdzony (to zadanie zostaje dla czlowieka, kontrola dla liczb
    zostaje bez zmian)."""
    db, workspace_id = workspace
    statement, fact, task = _make_numeric_fact(
        db,
        workspace_id,
        {"type": "range", "min": 2.0, "max": 3.0, "unit": "mm"},
        canonical_unit="degC",
        review_reason="jednostka kandydata 'mm' != jednostka koncepcji 'degC'",
    )

    auto_approve_text_value_facts()

    db.refresh(statement)
    db.refresh(fact)
    assert statement.status == "pending_review"
    assert fact.status == "pending_review"


@pytest.fixture
def compare_scenario():
    # redaktor w GUI nie wie co to subject_id/concept_id, wiec decide()/
    # approve_fact() musza same odpalic compare_facts po zatwierdzeniu -
    # ten fixture (wzorem tests/test_compare.py) buduje subject+concept, zeby
    # to zweryfikowac na realnym konflikcie, nie na mocku.
    db = SessionLocal()
    ws = Workspace(name="pytest-tmp-decisions-autocompare")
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
        t.id
        for t in db.query(ReviewTask)
        .filter(ReviewTask.target_type == "conflict_group", ReviewTask.target_id.in_(group_ids))
        .all()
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


def _make_statement_and_fact(db, version_id, subject_id, concept_id, value_json, status):
    statement = SourceStatement(
        source_version_id=version_id, statement_kind="descriptive_fact", assertion_mode="is",
        text="t", conditions_json={"context_state": "not_stated", "items": []}, status=status,
    )
    db.add(statement)
    db.commit()
    fact = Fact(
        source_statement_id=statement.id, subject_id=subject_id, concept_id=concept_id,
        original_value_json=value_json, conditions_json={"context_state": "not_stated", "items": []}, status=status,
    )
    db.add(fact)
    db.commit()
    return statement, fact


def test_decide_approve_extraction_review_triggers_compare_facts(compare_scenario):
    db, subject_id, concept_id, version_id = compare_scenario
    _stmt_a, fact_a = _make_statement_and_fact(
        db, version_id, subject_id, concept_id, {"type": "scalar", "value": 1, "unit": None}, status="approved"
    )
    statement_b, fact_b = _make_statement_and_fact(
        db, version_id, subject_id, concept_id, {"type": "scalar", "value": 2, "unit": None}, status="pending_review"
    )
    task = ReviewTask(
        task_type="extraction_review", target_type="source_statement", target_id=statement_b.id,
        question_json={"reason": "test"},
    )
    db.add(task)
    db.commit()

    decide(task.id, "approve")

    # fact_a byl juz approved, fact_b wlasnie zostal zatwierdzony przez
    # decide() - to samo wywolanie MUSI odpalic compare_facts(subject, concept)
    # bez udzialu redaktora, inaczej konflikt nigdy nie trafi do kolejki.
    group = db.query(ConflictGroup).filter_by(subject_id=subject_id, concept_id=concept_id).one()
    assert group.classification == "real_conflict"
    member_fact_ids = {m.fact_id for m in db.query(ConflictMember).filter_by(conflict_group_id=group.id).all()}
    assert member_fact_ids == {fact_a.id, fact_b.id}
    assert db.query(ReviewTask).filter_by(task_type="conflict_review", target_id=group.id).count() == 1


def test_approve_fact_triggers_compare_facts(compare_scenario):
    db, subject_id, concept_id, version_id = compare_scenario
    _stmt_a, fact_a = _make_statement_and_fact(
        db, version_id, subject_id, concept_id, {"type": "scalar", "value": 1, "unit": None}, status="approved"
    )
    _stmt_b, fact_b = _make_statement_and_fact(
        db, version_id, subject_id, concept_id, {"type": "scalar", "value": 2, "unit": None}, status="candidate"
    )

    approve_fact(fact_b.id)

    group = db.query(ConflictGroup).filter_by(subject_id=subject_id, concept_id=concept_id).one()
    assert group.classification == "real_conflict"
