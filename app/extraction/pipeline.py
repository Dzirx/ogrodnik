"""Etap 5 orkiestracja (architektura, sekcja 8): extract_facts_for_version.

Iteruje source_blocks danej wersji (bez table_candidate - to Etap E per
kryterium akceptacji #10), buduje context_bundle i kandydatow liczb, woła
LLM, waliduje deterministycznie i zapisuje source_statements/facts/evidence.
Kazdy nieprzechodzacy walidacji wpis dostaje status=pending_review i
review_task, zamiast trafic do generowania.
"""

import re
from datetime import datetime

from app.db.base import SessionLocal
from app.db.models import (
    Concept,
    ConceptAlias,
    ConditionDimension,
    DocumentSection,
    Evidence,
    Fact,
    FactEvidence,
    PipelineRun,
    ReviewTask,
    SourceBlock,
    SourceStatement,
    SourceVersion,
    Subject,
)
from app.extraction.compare import effective_signature
from app.extraction.conditions import resolve_conditions
from app.extraction.context import build_context_bundle
from app.extraction.llm import MODEL_NAME, PROMPT_VERSION, extract_statements
from app.extraction.numbers import NumberCandidate, find_number_candidates
from app.extraction.validate import validate_statement

CODE_VERSION = "b4"

# Linijka spisu tresci (naglowek + kropki-prowadnice + numer strony, np.
# "6.7.  Ogławianie . . . . . . . . . . . . 64") nie zawiera zadnej informacji
# o uprawie - to czysto strukturalny fragment ksiazki. AI dostajac taki
# fragment regularnie mylilo caly cytat ze slowami "Spis treści" (nie
# zgadzajacym sie z rzeczywistym blokiem), przez co te linijki i tak zawsze
# koncza w kolejce jako pending_review - lepiej w ogole nie wolac LLM.
_TOC_DOT_LEADER_RE = re.compile(r"(\.\s*){5,}\d+\s*$")


def _looks_like_table_of_contents_entry(text: str) -> bool:
    return bool(_TOC_DOT_LEADER_RE.search(text))


def extract_facts_for_version(source_version_id: int) -> None:
    db = SessionLocal()
    run = None
    try:
        version = db.get(SourceVersion, source_version_id)
        if version is None:
            raise ValueError(f"source_version {source_version_id} nie istnieje")
        workspace_id = version.source.workspace_id

        run = PipelineRun(
            run_type="extraction",
            input_version_id=version.id,
            model_name=MODEL_NAME,
            prompt_version=PROMPT_VERSION,
            code_version=CODE_VERSION,
            status="running",
        )
        db.add(run)
        db.commit()

        known_concepts = [
            {"code": c.code, "label": c.label}
            for c in db.query(Concept).filter_by(workspace_id=workspace_id, status="approved").all()
        ]
        known_dimensions = [
            {"code": d.code, "label": d.label}
            for d in db.query(ConditionDimension).filter_by(workspace_id=workspace_id, status="approved").all()
        ]
        default_subject = (
            db.query(Subject).filter_by(workspace_id=workspace_id, name="pomidor").one_or_none()
        )

        blocks = (
            db.query(SourceBlock)
            .join(DocumentSection, DocumentSection.id == SourceBlock.section_id)
            .filter(
                DocumentSection.source_version_id == source_version_id,
                SourceBlock.block_type != "table_candidate",
            )
            .order_by(SourceBlock.id)
            .all()
        )

        for block in blocks:
            process_block(db, block, run, known_concepts, known_dimensions, default_subject, workspace_id)

        run.status = "done"
        run.finished_at = datetime.utcnow()
        db.commit()
    except Exception:
        db.rollback()
        if run is not None:
            db.refresh(run)
            run.status = "error"
            run.finished_at = datetime.utcnow()
            db.commit()
        raise
    finally:
        db.close()


def process_block(db, block, run, known_concepts, known_dimensions, default_subject, workspace_id) -> None:
    if _looks_like_table_of_contents_entry(block.text):
        return
    number_candidates = find_number_candidates(block.text)
    context_bundle = build_context_bundle(db, block)
    result = extract_statements(context_bundle, number_candidates, known_concepts, known_dimensions)

    for raw in result.get("statements", []):
        _persist_statement(db, block, raw, number_candidates, run, default_subject, workspace_id)
    db.commit()


def _resolve_concept(db, concept_code: str | None, workspace_id: int) -> Concept | None:
    if not concept_code:
        return None
    if not concept_code.startswith("new:"):
        return db.query(Concept).filter_by(workspace_id=workspace_id, code=concept_code).one_or_none()

    label = concept_code[len("new:") :].strip() or concept_code
    normalized = label.strip().lower()

    # 1) alias juz potwierdzony przez redaktora (aktywacja ConceptAlias -
    #    mirror ConditionAlias.ilike() w conditions.py).
    alias = (
        db.query(ConceptAlias)
        .join(Concept, Concept.id == ConceptAlias.concept_id)
        .filter(Concept.workspace_id == workspace_id, ConceptAlias.scope == "workspace")
        .filter(ConceptAlias.alias_text.ilike(normalized))
        .one_or_none()
    )
    if alias is not None:
        return db.get(Concept, alias.concept_id)

    # 2) dokladny kod juz istnieje (stara sciezka "existing").
    existing = db.query(Concept).filter_by(workspace_id=workspace_id, code=label[:64]).one_or_none()
    if existing:
        return existing

    # 3) naprawde nowy - candidate + ReviewTask. Bez tego (jak dotad) koncept
    # nigdy nie mial zadnej sciezki do "approved" - patrz docs/plans.
    concept = Concept(
        workspace_id=workspace_id, code=label[:64], label=label[:255], data_type="text", status="candidate"
    )
    db.add(concept)
    db.flush()
    db.add(
        ReviewTask(
            task_type="concept_review",
            target_type="concept",
            target_id=concept.id,
            question_json={"label": concept.label},
        )
    )
    db.flush()  # sesja autoflush=False - jak przy ReviewTask dla condition_review
    return concept


def _build_value_json(raw: dict, number_candidates: list[NumberCandidate]) -> dict:
    idx = raw.get("number_candidate_index")
    if idx is not None:
        matching = next((c for c in number_candidates if c.index == idx), None)
        if matching is not None:
            return matching.parsed
    if raw.get("value_text"):
        return {"type": "text", "value": raw["value_text"]}
    return {"type": "text", "value": raw["evidence_quote"]}


def _build_conditions_json(raw: dict) -> dict:
    conditions_raw = raw.get("conditions_raw") or []
    if not conditions_raw:
        return {"context_state": "not_stated", "items": []}
    return {
        "context_state": "unknown",  # mapowanie na condition_values to Etap 6 (B5)
        "items": [
            {
                "dimension": c["dimension_hint"],
                "value": None,
                "raw_text": c["value_text"],
                "mapping_status": "unmapped",
            }
            for c in conditions_raw
        ],
    }


def _persist_statement(db, block, raw: dict, number_candidates, run, default_subject, workspace_id) -> None:
    concept = _resolve_concept(db, raw.get("concept_code"), workspace_id)
    has_value = raw.get("number_candidate_index") is not None or bool(raw.get("value_text"))

    if has_value:
        ok, review_reason, offsets = validate_statement(raw, number_candidates, concept, block.text)
    else:
        # Zdania jakosciowe (bez liczby) nie przechodza scislej kontroli
        # dokladnosci cytatu - decyzja produktowa: bledna liczba w materiale
        # to inny rodzaj ryzyka niz nieco inaczej sformulowane zdanie opisowe
        # (parafraza/uciecie przez AI). Auto-zatwierdzenie dzieje sie nizej,
        # po resolve_conditions - do tego czasu nie wiadomo jeszcze, czy
        # zgloszony warunek (jesli jakis) jest rozstrzygalny.
        ok, review_reason, offsets = True, None, None

    start_offset, end_offset = offsets if offsets else (0, 0)

    evidence = Evidence(
        source_block_id=block.id,
        quote_text=raw["evidence_quote"],
        start_offset=start_offset,
        end_offset=end_offset,
        locator_json={"source_block_id": block.id},
        evidence_status="draft",
    )
    db.add(evidence)
    db.flush()

    source_version_id = block.section.source_version_id if block.section else None
    conditions_json = _build_conditions_json(raw)
    status = "candidate" if ok else "pending_review"

    statement = SourceStatement(
        source_version_id=source_version_id,
        subject_id=default_subject.id if default_subject else None,
        statement_kind=raw["statement_kind"],
        assertion_mode=raw["assertion_mode"],
        text=raw["evidence_quote"],
        evidence_id=evidence.id,
        conditions_json=conditions_json,
        extraction_run_id=run.id,
        status=status,
        review_reason=review_reason,
    )
    db.add(statement)
    db.flush()

    if concept is not None and has_value and raw["statement_kind"] != "irrelevant_or_administrative":
        fact = Fact(
            source_statement_id=statement.id,
            subject_id=default_subject.id if default_subject else None,
            concept_id=concept.id,
            original_value_json=_build_value_json(raw, number_candidates),
            original_value_text=raw.get("value_text"),
            conditions_json=conditions_json,
            status=status,
            review_reason=review_reason,
        )
        db.add(fact)
        db.flush()
        db.add(FactEvidence(fact_id=fact.id, evidence_id=evidence.id, role="primary"))

    resolve_conditions(db, workspace_id, statement)

    # Zdanie bez liczby, ktorego warunek jest juz rozstrzygalny (nie
    # "unknown" - patrz effective_signature), przechodzi od razu do
    # approved. Bez tego zostaloby przy "candidate" NA ZAWSZE - nie istnieje
    # zadna inna sciezka do "approved" dla statementu bez powiazanego Fact.
    if not has_value and effective_signature(statement) is not None:
        statement.status = "approved"
        evidence.evidence_status = "approved"

    if not ok:
        db.add(
            ReviewTask(
                task_type="extraction_review",
                target_type="source_statement",
                target_id=statement.id,
                question_json={"reason": review_reason, "evidence_quote": raw["evidence_quote"]},
            )
        )
