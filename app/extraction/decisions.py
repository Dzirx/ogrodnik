"""Kolejka decyzji (architektura, sekcja 6.4). Decyzja zawsze ma typ, autora
i uzasadnienie - nie jest faktem ze zrodla. Rozstrzyga review_task i
aktualizuje cykl statusow z sekcji 6.3 (candidate -> approved | rejected).

Zatwierdzenie statement/fact propaguje evidence_status='approved' na jego
Evidence (bez tego marker dowodu w Etapie C nigdy nie moglby sie rozwiazac -
§9.4/kryterium #14). Bezpieczne bez sprawdzania "czy juz approved z innego
powodu", bo w obecnym pipeline (app/extraction/pipeline.py) kazdy
SourceStatement ma dokladnie jedno, nigdy niewspoldzielone Evidence -
zalozenie do zweryfikowania, jesli przyszly etap zacznie dzielic evidence
miedzy statements/facts.
"""

from datetime import datetime

from app.db.base import SessionLocal
from app.db.models import (
    ConditionAlias,
    ConditionValue,
    Decision,
    Evidence,
    Fact,
    FactEvidence,
    ReviewTask,
    SourceStatement,
)


def list_review_tasks(task_type: str | None = None, status: str = "open", limit: int = 20) -> list[dict]:
    db = SessionLocal()
    try:
        query = db.query(ReviewTask).filter_by(status=status)
        if task_type:
            query = query.filter_by(task_type=task_type)
        tasks = query.order_by(ReviewTask.id).limit(limit).all()
        return [
            {
                "id": t.id,
                "task_type": t.task_type,
                "target_type": t.target_type,
                "target_id": t.target_id,
                "question": t.question_json,
            }
            for t in tasks
        ]
    finally:
        db.close()


def decide(
    task_id: int,
    action: str,
    merge_into: str | None = None,
    decided_by: str = "redaktor",
    note: str | None = None,
) -> str:
    if action not in ("approve", "reject"):
        raise ValueError(f"nieznana akcja: {action} (approve|reject)")

    db = SessionLocal()
    try:
        task = db.get(ReviewTask, task_id)
        if task is None:
            raise ValueError(f"review_task {task_id} nie istnieje")
        if task.status == "resolved":
            raise ValueError(f"review_task {task_id} jest juz rozwiazany")

        if task.task_type == "extraction_review":
            summary = _decide_extraction(db, task, approve=(action == "approve"), decided_by=decided_by, note=note)
        elif task.task_type == "condition_review":
            summary = _decide_condition(
                db, task, approve=(action == "approve"), merge_into=merge_into, decided_by=decided_by, note=note
            )
        else:
            raise ValueError(f"decide nie obsluguje jeszcze task_type={task.task_type}")

        db.commit()
        return summary
    finally:
        db.close()


def _decide_extraction(db, task: ReviewTask, approve: bool, decided_by: str, note: str | None) -> str:
    statement = db.get(SourceStatement, task.target_id)
    new_status = "approved" if approve else "rejected"
    statement.status = new_status
    for fact in db.query(Fact).filter_by(source_statement_id=statement.id).all():
        fact.status = new_status

    if approve and statement.evidence_id is not None:
        evidence = db.get(Evidence, statement.evidence_id)
        if evidence is not None:
            evidence.evidence_status = "approved"

    _resolve_task(db, task)
    db.add(
        Decision(
            task_id=task.id,
            decision_type="approve_statement" if approve else "reject_statement",
            payload_json={"source_statement_id": statement.id},
            decided_by=decided_by,
            note=note,
        )
    )
    return f"source_statement {statement.id} -> {new_status}"


def _decide_condition(db, task: ReviewTask, approve: bool, merge_into: str | None, decided_by: str, note: str | None) -> str:
    candidate_value = db.get(ConditionValue, task.target_id)
    raw_text = task.question_json.get("raw_text", candidate_value.label)

    if not approve:
        candidate_value.status = "rejected"
        _resolve_task(db, task)
        db.add(
            Decision(
                task_id=task.id,
                decision_type="reject_condition_value",
                payload_json={"condition_value_id": candidate_value.id, "raw_text": raw_text},
                decided_by=decided_by,
                note=note,
            )
        )
        return f"condition_value {candidate_value.id} -> rejected"

    if merge_into:
        target_value = (
            db.query(ConditionValue)
            .filter_by(dimension_id=candidate_value.dimension_id, code=merge_into)
            .one()
        )
        candidate_value.status = "superseded"
    else:
        target_value = candidate_value
        candidate_value.status = "approved"

    db.add(
        ConditionAlias(
            dimension_id=candidate_value.dimension_id,
            value_id=target_value.id,
            alias_text=raw_text,
            scope="workspace",
            confirmed_by=decided_by,
            status="approved",
        )
    )
    _resolve_task(db, task)
    db.add(
        Decision(
            task_id=task.id,
            decision_type="merge_condition_alias" if merge_into else "confirm_condition_value",
            payload_json={
                "condition_value_id": candidate_value.id,
                "target_value_id": target_value.id,
                "raw_text": raw_text,
            },
            decided_by=decided_by,
            note=note,
        )
    )
    return f"condition_value {candidate_value.id} -> alias '{raw_text}' potwierdzony na {target_value.code}"


def _resolve_task(db, task: ReviewTask) -> None:
    task.status = "resolved"
    task.resolved_at = datetime.utcnow()


def approve_fact(fact_id: int, decided_by: str = "redaktor", note: str | None = None) -> str:
    """Bezposrednie przejscie candidate -> approved bez review_task (§6.3:
    candidate moze przejsc w approved bez posrednictwa pending_review -
    dotyczy faktow, ktore przeszly walidacje automatyczna i redaktor po
    przegladzie potwierdza je recznie, bez wczesniej wykrytego problemu)."""
    db = SessionLocal()
    try:
        fact = db.get(Fact, fact_id)
        if fact is None:
            raise ValueError(f"fact {fact_id} nie istnieje")
        if fact.status not in ("candidate", "pending_review"):
            raise ValueError(f"fact {fact_id} ma status '{fact.status}', nie mozna zatwierdzic")

        fact.status = "approved"
        statement = db.get(SourceStatement, fact.source_statement_id)
        if statement is not None and statement.status in ("candidate", "pending_review"):
            statement.status = "approved"

        primary_link = (
            db.query(FactEvidence).filter_by(fact_id=fact.id, role="primary").one_or_none()
        )
        if primary_link is not None:
            evidence = db.get(Evidence, primary_link.evidence_id)
            if evidence is not None:
                evidence.evidence_status = "approved"

        db.add(
            Decision(
                task_id=None,
                decision_type="approve_fact",
                payload_json={"fact_id": fact.id},
                decided_by=decided_by,
                note=note,
            )
        )
        db.commit()
        return f"fact {fact.id} -> approved"
    finally:
        db.close()


def backfill_evidence_status() -> int:
    """Korekta danych (nie migracja schematu): przed wprowadzeniu propagacji
    evidence_status w tym module, statements/facts zatwierdzone wczesniej
    zostaly z Evidence w stanie 'draft'. Uruchomic raz po wdrozeniu tej
    zmiany. Zwraca liczbe skorygowanych wierszy evidence."""
    db = SessionLocal()
    try:
        evidence_ids: set[int] = set()

        for statement in db.query(SourceStatement).filter_by(status="approved").all():
            if statement.evidence_id is not None:
                evidence_ids.add(statement.evidence_id)

        approved_fact_ids = [f.id for f in db.query(Fact).filter_by(status="approved").all()]
        for link in (
            db.query(FactEvidence)
            .filter(FactEvidence.fact_id.in_(approved_fact_ids), FactEvidence.role == "primary")
            .all()
        ):
            evidence_ids.add(link.evidence_id)

        updated = 0
        for evidence in db.query(Evidence).filter(Evidence.id.in_(evidence_ids)).all():
            if evidence.evidence_status != "approved":
                evidence.evidence_status = "approved"
                updated += 1

        db.commit()
        return updated
    finally:
        db.close()
