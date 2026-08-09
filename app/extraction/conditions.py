"""Etap 6 (architektura, sekcja 8): mapowanie surowych fraz warunkow na
condition_values. Nierozpoznana fraza dostaje JEDEN candidate ConditionValue
i JEDEN review_task per (dimension, fraza) - nie per fakt (kryterium
akceptacji #8). Po decyzji (ConditionAlias) kolejne wystapienia tej samej
frazy mapuja sie automatycznie.
"""

import hashlib

from app.db.base import SessionLocal
from app.db.models import (
    ConditionAlias,
    ConditionDimension,
    ConditionValue,
    Fact,
    ReviewTask,
    SourceStatement,
    SourceVersion,
)


def resolve_conditions_for_version(source_version_id: int) -> None:
    """Ponownie mapuje warunki juz zapisanych source_statements danej wersji
    - bez wywolania LLM. Uzywane do backfillu po dodaniu nowych aliasow/
    slownika, albo po decyzji redaktora (kryterium akceptacji #9)."""
    db = SessionLocal()
    try:
        version = db.get(SourceVersion, source_version_id)
        if version is None:
            raise ValueError(f"source_version {source_version_id} nie istnieje")
        workspace_id = version.source.workspace_id

        statements = db.query(SourceStatement).filter_by(source_version_id=source_version_id).all()
        for statement in statements:
            resolve_conditions(db, workspace_id, statement)
        db.commit()
    finally:
        db.close()


def resolve_conditions(db, workspace_id: int, statement: SourceStatement) -> None:
    conditions = dict(statement.conditions_json or {})
    items = conditions.get("items", [])
    if not items:
        return

    mapped_items = []
    all_mapped = True
    for item in items:
        value, mapped = _resolve_or_create_candidate(
            db, workspace_id, item["dimension"], item["raw_text"]
        )
        item = dict(item)
        item["value"] = value.code
        item["mapping_status"] = "mapped" if mapped else "unmapped"
        if not mapped:
            all_mapped = False
        mapped_items.append(item)

    conditions["items"] = mapped_items
    conditions["context_state"] = "complete" if all_mapped else "unknown"
    conditions["context_signature"] = _build_signature(mapped_items) if all_mapped else None

    statement.conditions_json = conditions
    for fact in db.query(Fact).filter_by(source_statement_id=statement.id).all():
        fact.conditions_json = conditions


def _resolve_or_create_candidate(
    db, workspace_id: int, dimension_hint: str, raw_text: str
) -> tuple[ConditionValue, bool]:
    dimension_code = dimension_hint.strip()[:64]
    dimension = (
        db.query(ConditionDimension).filter_by(workspace_id=workspace_id, code=dimension_code).one_or_none()
    )
    if dimension is None:
        dimension = ConditionDimension(
            workspace_id=workspace_id,
            code=dimension_code,
            label=dimension_hint.strip()[:255],
            status="candidate",
        )
        db.add(dimension)
        db.flush()

    normalized = raw_text.strip().lower()

    alias = (
        db.query(ConditionAlias)
        .filter_by(dimension_id=dimension.id, scope="workspace")
        .filter(ConditionAlias.alias_text.ilike(normalized))
        .one_or_none()
    )
    if alias is not None:
        return db.get(ConditionValue, alias.value_id), True

    exact_value = (
        db.query(ConditionValue).filter_by(dimension_id=dimension.id, code=raw_text.strip()).one_or_none()
    )
    if exact_value is not None:
        return exact_value, True

    candidate_code = _candidate_code(normalized)
    candidate_value = (
        db.query(ConditionValue).filter_by(dimension_id=dimension.id, code=candidate_code).one_or_none()
    )
    if candidate_value is None:
        candidate_value = ConditionValue(
            dimension_id=dimension.id,
            code=candidate_code,
            label=raw_text.strip()[:255],
            status="candidate",
        )
        db.add(candidate_value)
        db.flush()
        db.add(
            ReviewTask(
                task_type="condition_review",
                target_type="condition_value",
                target_id=candidate_value.id,
                question_json={"dimension": dimension.code, "raw_text": raw_text.strip()},
            )
        )
        db.flush()  # sesja ma autoflush=False - bez tego review_task jest
        # niewidoczny dla zapytan w tej samej, jeszcze nie zacommitowanej
        # transakcji (nie wplywa na trwaly zapis, tylko na odczyt "w trakcie").

    return candidate_value, False


def _candidate_code(normalized_text: str) -> str:
    """Kod o stalej dlugosci niezaleznie od dlugosci surowej frazy (model
    czasem zwraca cale zdanie jako value_text warunku, nie krotka fraze)."""
    digest = hashlib.sha256(normalized_text.encode("utf-8")).hexdigest()[:16]
    return f"candidate:{digest}"


def _build_signature(items: list[dict]) -> str:
    return "|".join(sorted(f"{item['dimension']}={item['value']}" for item in items))
