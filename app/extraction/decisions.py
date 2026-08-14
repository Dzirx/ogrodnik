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

import re
from datetime import datetime

from app.db.base import SessionLocal
from app.db.models import (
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
    SourceStatement,
    SourceVersion,
)
from app.extraction.compare import compare_facts, effective_signature
from app.extraction.conditions import resolve_conditions
from app.extraction.validate import normalize_unit

_HAS_DIGIT_RE = re.compile(r"\d")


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
    keep_fact_id: int | None = None,
    disjoint_pair: tuple[str, str] | None = None,
    concept_data_type: str | None = None,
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
            summary, affected_pairs = _decide_extraction(
                db, task, approve=(action == "approve"), decided_by=decided_by, note=note
            )
        elif task.task_type == "condition_review":
            summary = _decide_condition(
                db, task, approve=(action == "approve"), merge_into=merge_into, decided_by=decided_by, note=note
            )
            affected_pairs = []
        elif task.task_type == "concept_review":
            summary, affected_pairs = _decide_concept(
                db,
                task,
                approve=(action == "approve"),
                merge_into=merge_into,
                concept_data_type=concept_data_type,
                decided_by=decided_by,
                note=note,
            )
        elif task.task_type == "conflict_review":
            summary = _decide_conflict(
                db,
                task,
                action=action,
                keep_fact_id=keep_fact_id,
                disjoint_pair=disjoint_pair,
                decided_by=decided_by,
                note=note,
            )
            affected_pairs = []
        else:
            raise ValueError(f"decide nie obsluguje jeszcze task_type={task.task_type}")

        db.commit()
    finally:
        db.close()

    # compare_facts otwiera wlasna sesje (SessionLocal) - musi zobaczyc
    # zatwierdzenie faktu jako juz zacommitowane, wiec wolamy je PO db.commit()
    # powyzej, nie w tej samej transakcji (GUI: redaktor nie wie co to
    # subject_id/concept_id, zatwierdzenie faktu ma sam odpalic porownanie).
    for subject_id, concept_id in affected_pairs:
        compare_facts(subject_id, concept_id)

    return summary


def _decide_extraction(
    db, task: ReviewTask, approve: bool, decided_by: str, note: str | None
) -> tuple[str, list[tuple[int, int]]]:
    statement = db.get(SourceStatement, task.target_id)
    new_status = "approved" if approve else "rejected"
    statement.status = new_status
    facts = db.query(Fact).filter_by(source_statement_id=statement.id).all()
    for fact in facts:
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
    affected_pairs = [(f.subject_id, f.concept_id) for f in facts] if approve else []
    return f"source_statement {statement.id} -> {new_status}", affected_pairs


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


def _decide_concept(
    db,
    task: ReviewTask,
    approve: bool,
    merge_into: str | None,
    concept_data_type: str | None,
    decided_by: str,
    note: str | None,
) -> tuple[str, list[tuple[int, int]]]:
    """Mirror _decide_condition. Odejscie od 1:1 mirroringu: Fact.concept_id
    jest bezposrednim FK (nie stringiem w JSON jak dla warunkow) - scalenie
    musi fizycznie przepisac Fact.concept_id na juz istniejacych wierszach,
    inaczej fakty zostaja osierocone pod supersedowanym konceptem na zawsze.
    Patrz docs/plans."""
    candidate = db.get(Concept, task.target_id)
    if candidate is None:
        raise ValueError(f"concept {task.target_id} nie istnieje")

    if not approve:
        candidate.status = "rejected"
        _resolve_task(db, task)
        db.add(
            Decision(
                task_id=task.id,
                decision_type="reject_concept",
                payload_json={"concept_id": candidate.id, "label": candidate.label},
                decided_by=decided_by,
                note=note,
            )
        )
        return f"concept {candidate.id} -> rejected", []

    affected_pairs: set[tuple[int, int]] = set()

    if merge_into:
        target = (
            db.query(Concept)
            .filter_by(workspace_id=candidate.workspace_id, code=merge_into)
            .one_or_none()
        )
        if target is None:
            raise ValueError(f"koncept o kodzie '{merge_into}' nie istnieje w tym workspace")
        if target.id == candidate.id:
            raise ValueError("nie mozna scalic konceptu z samym soba")

        candidate.status = "superseded"

        moved_facts = db.query(Fact).filter_by(concept_id=candidate.id).all()
        for f in moved_facts:
            f.concept_id = target.id
            if f.status == "approved":
                affected_pairs.add((f.subject_id, target.id))

        # Domkniecie analogicznej dziury istniejacej dzis w _decide_condition
        # (target_value.status tam nigdy nie jest promowany przy merge) -
        # tutaj promujemy target, jesli sam byl jeszcze candidate.
        if target.status == "candidate":
            target.status = "approved"
            target_task = (
                db.query(ReviewTask)
                .filter_by(task_type="concept_review", target_type="concept", target_id=target.id, status="open")
                .one_or_none()
            )
            if target_task is not None:
                _resolve_task(db, target_task)
                db.add(
                    Decision(
                        task_id=target_task.id,
                        decision_type="approve_concept_via_merge",
                        payload_json={"concept_id": target.id, "merged_from_concept_id": candidate.id},
                        decided_by=decided_by,
                        note="automatycznie zatwierdzony jako cel scalenia innego konceptu",
                    )
                )

        db.add(
            ConceptAlias(
                concept_id=target.id,
                alias_text=candidate.label,
                scope="workspace",
                confirmed_by=decided_by,
                status="approved",
            )
        )
        outcome = f"concept {candidate.id} -> scalony z '{target.code}' ({len(moved_facts)} faktow przepisanych)"
        decision_type = "merge_concept_alias"
        payload = {
            "concept_id": candidate.id,
            "target_concept_id": target.id,
            "moved_fact_count": len(moved_facts),
        }
    else:
        candidate.status = "approved"
        if concept_data_type in ("numeric", "text", "categorical"):
            candidate.data_type = concept_data_type
        db.add(
            ConceptAlias(
                concept_id=candidate.id,
                alias_text=candidate.label,
                scope="workspace",
                confirmed_by=decided_by,
                status="approved",
            )
        )
        for f in db.query(Fact).filter_by(concept_id=candidate.id, status="approved").all():
            affected_pairs.add((f.subject_id, candidate.id))
        outcome = f"concept {candidate.id} -> approved"
        decision_type = "approve_concept"
        payload = {"concept_id": candidate.id}

    _resolve_task(db, task)
    db.add(
        Decision(
            task_id=task.id,
            decision_type=decision_type,
            payload_json=payload,
            decided_by=decided_by,
            note=note,
        )
    )
    return outcome, list(affected_pairs)


def _decide_conflict(
    db,
    task: ReviewTask,
    action: str,
    keep_fact_id: int | None,
    disjoint_pair: tuple[str, str] | None,
    decided_by: str,
    note: str | None,
) -> str:
    """Rozstrzyga conflict_review (dziura z Etapu B - decide() go dotad nie
    obslugiwal). `keep_fact_id`/`disjoint_pair` sa wzajemnie wykluczajace sie
    warianty akcji "approve" - ktory ma sens zalezy od `classification` w
    task.question_json (real_conflict -> keep_fact_id, needs_review ->
    disjoint_pair; unknown_context nie ma tu naprawy, tylko reject - patrz
    docs/plans, prawdziwa naprawa to osobny condition_review)."""
    group = db.get(ConflictGroup, task.target_id)
    if group is None:
        raise ValueError(f"conflict_group {task.target_id} nie istnieje")

    if action == "reject":
        group.status = "resolved"
        _resolve_task(db, task)
        db.add(
            Decision(
                task_id=task.id,
                decision_type="dismiss_conflict_review",
                payload_json={"conflict_group_id": group.id},
                decided_by=decided_by,
                note=note,
            )
        )
        return f"conflict_group {group.id} -> odrzucone (bez zmian w faktach)"

    if keep_fact_id is not None:
        member_fact_ids = {
            m.fact_id for m in db.query(ConflictMember).filter_by(conflict_group_id=group.id).all()
        }
        if keep_fact_id not in member_fact_ids:
            raise ValueError(f"fact {keep_fact_id} nie jest czlonkiem conflict_group {group.id}")
        for fact_id in member_fact_ids:
            fact = db.get(Fact, fact_id)
            fact.status = "approved" if fact_id == keep_fact_id else "rejected"
        group.status = "resolved"
        _resolve_task(db, task)
        db.add(
            Decision(
                task_id=task.id,
                decision_type="resolve_conflict_keep_fact",
                payload_json={"conflict_group_id": group.id, "keep_fact_id": keep_fact_id},
                decided_by=decided_by,
                note=note,
            )
        )
        return f"conflict_group {group.id} -> fact {keep_fact_id} zatwierdzony, reszta odrzucona"

    if disjoint_pair is not None:
        group.status = "resolved"
        _resolve_task(db, task)
        db.add(
            Decision(
                task_id=task.id,
                decision_type="mark_conditions_disjoint",
                payload_json={"pair": list(disjoint_pair), "conflict_group_id": group.id},
                decided_by=decided_by,
                note=note,
            )
        )
        return (
            f"warunki '{disjoint_pair[0]}' i '{disjoint_pair[1]}' oznaczone jako rozlaczne "
            f"(zadziala przy nastepnym porownaniu)"
        )

    raise ValueError("approve dla conflict_review wymaga keep_fact_id albo disjoint_pair")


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
        subject_id, concept_id = fact.subject_id, fact.concept_id
    finally:
        db.close()

    # patrz komentarz w decide() - compare_facts wolane po commicie, w
    # nowej sesji, zeby zobaczylo ten fakt jako juz approved.
    compare_facts(subject_id, concept_id)
    return f"fact {fact_id} -> approved"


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


def auto_approve_qualitative_statements() -> int:
    """Jednorazowa korekta danych (nie migracja schematu) - przed wprowadzeniem
    auto-zatwierdzania zdan bez liczby (app/extraction/pipeline.py::_persist_statement),
    statementy wyekstrahowane wczesniej utknely w 'candidate'/'pending_review'
    bez zadnej sciezki do 'approved'. Uzywa obecnosci cyfry w statement.text jako
    proxy "czy to fakt liczbowy" (SourceStatement nie ma zapisanego oryginalnego
    has_value) - kazdy cytat twierdzenia liczbowego prawie na pewno zawiera te
    cyfry w swoim tekscie. Statementy z nierozstrzygnietym warunkiem
    (effective_signature is None) NIE sa zatwierdzane - czekaja na
    condition_review, tak jak Facts. Idempotentna - bezpieczna do wielokrotnego
    uruchamiania, np. po kolejnej partii rozstrzygnietych condition_review.
    Zwraca liczbe zatwierdzonych statementow."""
    db = SessionLocal()
    try:
        candidates = (
            db.query(SourceStatement)
            .filter(SourceStatement.status.in_(["candidate", "pending_review"]))
            .all()
        )
        updated = 0
        for statement in candidates:
            if _HAS_DIGIT_RE.search(statement.text):
                continue  # ma cyfre - to prawdopodobnie fakt liczbowy, zostaw pod scisla weryfikacje
            if effective_signature(statement) is None:
                continue  # warunek zgloszony, ale niezmapowany (context_state='unknown') - czeka na condition_review

            statement.status = "approved"
            statement.review_reason = None
            if statement.evidence_id is not None:
                evidence = db.get(Evidence, statement.evidence_id)
                if evidence is not None:
                    evidence.evidence_status = "approved"

            open_task = (
                db.query(ReviewTask)
                .filter_by(
                    task_type="extraction_review",
                    target_type="source_statement",
                    target_id=statement.id,
                    status="open",
                )
                .one_or_none()
            )
            if open_task is not None:
                open_task.status = "resolved"
                open_task.resolved_at = datetime.utcnow()

            db.add(
                Decision(
                    task_id=open_task.id if open_task is not None else None,
                    decision_type="auto_approve_qualitative_statement",
                    payload_json={"source_statement_id": statement.id},
                    decided_by="system",
                    note="brak cyfry w cytacie - zdanie jakosciowe nie wymaga recznej weryfikacji dokladnosci cytatu",
                )
            )
            updated += 1

        db.commit()
        return updated
    finally:
        db.close()


def auto_approve_facts_with_verified_number() -> int:
    """Jednorazowa korekta danych (nie migracja schematu) - przed zmiana w
    app/extraction/validate.py (patrz docs/plans), fakt z poprawna
    liczba+jednostka, ale niezgodnym cytatem (artefakt PDF/parafraza AI),
    i tak szedl do pending_review - cytat byl sprawdzany PRZED liczba i
    blokowal cale sprawdzenie. Uzywa juz zapisanego Fact.original_value_json
    (typ scalar/range/ratio = dowod, ze number_candidate_index byl przy
    ekstrakcji prawidlowy - w przeciwnym razie _build_value_json zapisalby
    typ "text"). Idempotentna."""
    db = SessionLocal()
    try:
        facts = db.query(Fact).filter(Fact.status.in_(["candidate", "pending_review"])).all()
        updated = 0
        for fact in facts:
            value = fact.original_value_json or {}
            if value.get("type") not in ("scalar", "range", "ratio"):
                continue  # bez liczby - inna sciezka (auto_approve_qualitative_statements) albo wymaga recznej weryfikacji

            concept = db.get(Concept, fact.concept_id) if fact.concept_id else None
            if concept is not None and concept.canonical_unit is not None:
                if normalize_unit(value.get("unit")) != normalize_unit(concept.canonical_unit):
                    continue  # jednostka faktycznie sie nie zgadza - prawdziwy problem, zostaw do recznej weryfikacji

            statement = db.get(SourceStatement, fact.source_statement_id)
            fact.status = "approved"
            fact.review_reason = None
            if statement is not None and statement.status in ("candidate", "pending_review"):
                statement.status = "approved"
                statement.review_reason = None

            primary_link = db.query(FactEvidence).filter_by(fact_id=fact.id, role="primary").one_or_none()
            evidence = db.get(Evidence, primary_link.evidence_id) if primary_link is not None else None
            if evidence is not None:
                evidence.evidence_status = "approved"

            open_task = (
                db.query(ReviewTask)
                .filter_by(
                    task_type="extraction_review",
                    target_type="source_statement",
                    target_id=statement.id,
                    status="open",
                )
                .one_or_none()
                if statement is not None
                else None
            )
            if open_task is not None:
                open_task.status = "resolved"
                open_task.resolved_at = datetime.utcnow()

            db.add(
                Decision(
                    task_id=open_task.id if open_task is not None else None,
                    decision_type="auto_approve_fact_verified_number",
                    payload_json={"fact_id": fact.id},
                    decided_by="system",
                    note="liczba+jednostka zweryfikowane deterministycznie - niezgodnosc cytatu (artefakt/parafraza) nie blokuje",
                )
            )
            updated += 1

        db.commit()
        return updated
    finally:
        db.close()


_BAD_QUOTE_NO_NUMBER_REASON = "evidence_quote nie jest cytatem z biezacego bloku"


def auto_approve_text_value_facts() -> int:
    """Jednorazowa korekta danych (nie migracja schematu) - przed zmiana w
    app/extraction/validate.py (patrz docs/plans, decyzja produktowa
    2026-08-13: kontrola redaktora zostaje wylacznie dla liczb), statementy
    BEZ liczby (idx is None w validate_statement) z niezgodnym cytatem
    (artefakt PDF/parafraza AI) i tak szly do pending_review - to byl jedyny
    pozostajacy przypadek, dla ktorego cytat blokowal. Filtruje po
    SourceStatement.review_reason (nie po Fact.original_value_json jak
    auto_approve_facts_with_verified_number) - ten dokladny tekst jest
    zapisywany WYLACZNIE w branchu "idx is None" walidatora, wiec lapie
    tez statementy bez zadnego powiazanego Fact (concept_code=None z LLM -
    fact nigdy nie powstal, ale statement i tak czekal w kolejce). Idempotentna."""
    db = SessionLocal()
    try:
        statements = (
            db.query(SourceStatement)
            .filter(
                SourceStatement.status.in_(["candidate", "pending_review"]),
                SourceStatement.review_reason == _BAD_QUOTE_NO_NUMBER_REASON,
            )
            .all()
        )
        updated = 0
        for statement in statements:
            statement.status = "approved"
            statement.review_reason = None

            if statement.evidence_id is not None:
                evidence = db.get(Evidence, statement.evidence_id)
                if evidence is not None:
                    evidence.evidence_status = "approved"

            for fact in db.query(Fact).filter_by(source_statement_id=statement.id).all():
                fact.status = "approved"
                fact.review_reason = None

            open_task = (
                db.query(ReviewTask)
                .filter_by(
                    task_type="extraction_review",
                    target_type="source_statement",
                    target_id=statement.id,
                    status="open",
                )
                .one_or_none()
            )
            if open_task is not None:
                open_task.status = "resolved"
                open_task.resolved_at = datetime.utcnow()

            db.add(
                Decision(
                    task_id=open_task.id if open_task is not None else None,
                    decision_type="auto_approve_text_value_fact",
                    payload_json={"source_statement_id": statement.id},
                    decided_by="system",
                    note="statement bez liczby - niezgodnosc cytatu (artefakt/parafraza) nie blokuje, kontrola zostaje tylko dla liczb",
                )
            )
            updated += 1

        db.commit()
        return updated
    finally:
        db.close()


def auto_approve_pending_concepts() -> int:
    """Jednorazowa korekta danych (nie migracja schematu) - przed zmiana w
    app/extraction/pipeline.py::_resolve_concept (patrz docs/plans, decyzja
    produktowa 2026-08-13: kontrola redaktora zostaje wylacznie dla liczb,
    kategoryzacja pojec jest oddana AI), nowe pojecia utykaly w 'candidate'
    czekajac na concept_review, ktory nikt nie kliknal (110 z faktami + 226
    bez faktow). Zatwierdza WSZYSTKIE candidate Concept, niezaleznie od
    liczby faktow - po usunieciu kontroli nie ma powodu rozny traktowac
    pustych konceptow. Idempotentna."""
    db = SessionLocal()
    try:
        concepts = db.query(Concept).filter_by(status="candidate").all()
        updated = 0
        for concept in concepts:
            concept.status = "approved"

            open_task = (
                db.query(ReviewTask)
                .filter_by(
                    task_type="concept_review",
                    target_type="concept",
                    target_id=concept.id,
                    status="open",
                )
                .one_or_none()
            )
            if open_task is not None:
                open_task.status = "resolved"
                open_task.resolved_at = datetime.utcnow()

            db.add(
                Decision(
                    task_id=open_task.id if open_task is not None else None,
                    decision_type="auto_approve_pending_concept",
                    payload_json={"concept_id": concept.id, "label": concept.label},
                    decided_by="system",
                    note="kategoryzacja pojec oddana AI - kontrola redaktora zostaje tylko dla liczb",
                )
            )
            updated += 1

        db.commit()
        return updated
    finally:
        db.close()


def auto_approve_pending_condition_values() -> dict:
    """Jednorazowa korekta danych (nie migracja schematu) - przed zmiana w
    app/extraction/conditions.py::_resolve_or_create_candidate (patrz
    docs/plans, decyzja produktowa 2026-08-13: kontrola redaktora zostaje
    wylacznie dla liczb, ta sama zasada co dla pojec), nowe wartosci warunkow
    utykaly w 'candidate' czekajac na condition_review (168 otwartych).

    Zatwierdza TYLKO wartosci pod juz zatwierdzonym wymiarem
    (ConditionDimension.status='approved') - wartosci pod wciaz-candidate
    wymiarem (wiadomo, ze 24 z 27 istniejacych wymiarow to duplikaty/smiec,
    patrz docs/plans) zostaja NIETKNIETE, ich zadania zostaja otwarte - to
    swiadome ograniczenie zakresu (sprzatanie samych wymiarow to osobna,
    jeszcze niepodjeta decyzja), nie efekt uboczny.

    ConditionValue.status nie wystarczy - SourceStatement/Fact.conditions_json
    zapisane przy ekstrakcji maja zamrozony context_state='unknown' z czasu,
    gdy wartosc byla jeszcze candidate; effective_signature() (compare.py,
    uzywane rowniez przez app/generation/eligibility.py) czyta ten zapisany
    stan, nie zywy status ConditionValue - bez ponownego rozwiazania te
    statementy/facts zostalyby zablokowane dla generowania na zawsze mimo
    zamknietego zadania. Druga faza tej funkcji wiec ponownie rozwiazuje
    WSZYSTKIE SourceStatement z context_state='unknown' (nie tylko
    candidate/pending_review - juz approved Fact mogl miec ten sam problem).

    Nie zatwierdza samych SourceStatement/Fact (patrz auto_approve_qualitative_statements/
    _with_verified_number/_text_value_facts - trzeba je odpalic ponownie PO
    tej funkcji, zeby zmiescic nowo odblokowane statementy do approved).
    Idempotentna."""
    db = SessionLocal()
    try:
        values = (
            db.query(ConditionValue)
            .join(ConditionDimension, ConditionDimension.id == ConditionValue.dimension_id)
            .filter(ConditionValue.status == "candidate", ConditionDimension.status == "approved")
            .all()
        )
        approved_values = 0
        for value in values:
            value.status = "approved"

            open_task = (
                db.query(ReviewTask)
                .filter_by(
                    task_type="condition_review",
                    target_type="condition_value",
                    target_id=value.id,
                    status="open",
                )
                .one_or_none()
            )
            if open_task is not None:
                open_task.status = "resolved"
                open_task.resolved_at = datetime.utcnow()

            db.add(
                Decision(
                    task_id=open_task.id if open_task is not None else None,
                    decision_type="auto_approve_pending_condition_value",
                    payload_json={"condition_value_id": value.id, "label": value.label},
                    decided_by="system",
                    note="wartosc warunku bez liczby pod juz zatwierdzonym wymiarem - kategoryzacja oddana AI",
                )
            )
            approved_values += 1

        reresolved_statements = 0
        for statement in db.query(SourceStatement).all():
            conditions = statement.conditions_json or {}
            if conditions.get("context_state") != "unknown":
                continue
            version = db.get(SourceVersion, statement.source_version_id)
            if version is None:
                continue
            resolve_conditions(db, version.source.workspace_id, statement)
            reresolved_statements += 1

        db.commit()
        return {"approved_values": approved_values, "reresolved_statements": reresolved_statements}
    finally:
        db.close()


def backfill_concept_review_tasks(min_fact_count: int = 0) -> dict:
    """Jednorazowa korekta danych (nie migracja schematu) - tworzy retroaktywnie
    concept_review dla Concept.status=='candidate' bez juz istniejacego
    review_task (przed dobudowaniu tego mechanizmu, _resolve_concept nigdy nie
    tworzyl ReviewTask przy tworzeniu candidate Concept - patrz docs/plans).
    min_fact_count filtruje wolumen - concepty z realnymi faktami dostaja
    priority=1 (wyzej w kolejce po sortowaniu), bez faktow priority=0.
    Idempotentna - bezpieczna do wielokrotnego uruchamiania z rosnacym
    min_fact_count."""
    db = SessionLocal()
    try:
        created = skipped_has_task = skipped_low_priority = 0
        for concept in db.query(Concept).filter_by(status="candidate").all():
            fact_count = db.query(Fact).filter_by(concept_id=concept.id).count()
            if fact_count < min_fact_count:
                skipped_low_priority += 1
                continue
            exists = (
                db.query(ReviewTask)
                .filter_by(task_type="concept_review", target_type="concept", target_id=concept.id)
                .one_or_none()
            )
            if exists is not None:
                skipped_has_task += 1
                continue
            db.add(
                ReviewTask(
                    task_type="concept_review",
                    target_type="concept",
                    target_id=concept.id,
                    priority=1 if fact_count > 0 else 0,
                    question_json={"label": concept.label, "fact_count": fact_count},
                )
            )
            created += 1
        db.commit()
        return {"created": created, "skipped_has_task": skipped_has_task, "skipped_low_priority": skipped_low_priority}
    finally:
        db.close()
