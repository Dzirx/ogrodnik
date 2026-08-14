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
        value, mapped, dimension_code = _resolve_or_create_candidate(
            db, workspace_id, item["dimension"], item["raw_text"]
        )
        item = dict(item)
        if value is None:
            item["mapping_status"] = "unmapped"
            all_mapped = False
        else:
            # dimension_code jest juz oczyszczony z ewentualnego prefiksu
            # "new:" - inaczej ten prefiks trwale zanieczyszczalby
            # context_signature (patrz docs/plans).
            item["dimension"] = dimension_code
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
) -> tuple[ConditionValue | None, bool, str | None]:
    hint = dimension_hint.strip()
    if hint.startswith("new:"):
        dimension_code = hint[len("new:") :].strip()[:64]
        dimension = (
            db.query(ConditionDimension).filter_by(workspace_id=workspace_id, code=dimension_code).one_or_none()
        )
        if dimension is None:
            dimension = ConditionDimension(
                workspace_id=workspace_id,
                code=dimension_code,
                label=dimension_code[:255],
                status="candidate",
            )
            db.add(dimension)
            db.flush()
    else:
        dimension_code = hint[:64]
        dimension = (
            db.query(ConditionDimension).filter_by(workspace_id=workspace_id, code=dimension_code).one_or_none()
        )
        if dimension is None:
            # Brak dopasowania do znanego wymiaru i brak explicit "new:" -
            # NIE tworzymy nowego ConditionDimension (to byla przyczyna
            # dziesiatkow zduplikowanych/smieciowych wymiarow w slowniku,
            # patrz docs/plans). Pozycja zostaje nierozwiazana, tak jak dzis
            # nieznana WARTOSC - statement zostaje przy context_state=unknown.
            return None, False, None

    normalized = raw_text.strip().lower()

    alias = (
        db.query(ConditionAlias)
        .filter_by(dimension_id=dimension.id, scope="workspace")
        .filter(ConditionAlias.alias_text.ilike(normalized))
        .one_or_none()
    )
    if alias is not None:
        return db.get(ConditionValue, alias.value_id), True, dimension.code

    exact_value = (
        db.query(ConditionValue).filter_by(dimension_id=dimension.id, code=raw_text.strip()).one_or_none()
    )
    if exact_value is not None:
        return exact_value, True, dimension.code

    candidate_code = _candidate_code(normalized)
    candidate_value = (
        db.query(ConditionValue).filter_by(dimension_id=dimension.id, code=candidate_code).one_or_none()
    )
    if candidate_value is None:
        # Decyzja produktowa (2026-08-13): kontrola redaktora zostaje
        # wylacznie dla liczb - nowa wartosc warunku (bez liczby) jest od
        # razu approved, bez condition_review. Mirror _resolve_concept w
        # pipeline.py. Nie dotyczy to samego wymiaru - patrz `mapped` nizej.
        candidate_value = ConditionValue(
            dimension_id=dimension.id,
            code=candidate_code,
            label=raw_text.strip()[:255],
            status="approved",
        )
        db.add(candidate_value)
        db.flush()

    # `mapped` wymaga TEZ zatwierdzonego wymiaru, nie tylko wartosci - gdy
    # wymiar jest wciaz "candidate" (dopiero co utworzony przez "new:", patrz
    # branch wyzej), wartosc mimo statusu approved NIE jest uznawana za mapped
    # - context_state zostaje "unknown", tak jak dzis. Bez tego auto-zatwierdzenie
    # wartosci pod jeszcze niezweryfikowanym (potencjalnie zduplikowanym/
    # smieciowym, patrz docs/plans) wymiarem po cichu wciagaloby go do uzycia
    # w porownaniach/generowaniu materialu.
    mapped = candidate_value.status == "approved" and dimension.status == "approved"
    return candidate_value, mapped, dimension.code


def _candidate_code(normalized_text: str) -> str:
    """Kod o stalej dlugosci niezaleznie od dlugosci surowej frazy (model
    czasem zwraca cale zdanie jako value_text warunku, nie krotka fraze)."""
    digest = hashlib.sha256(normalized_text.encode("utf-8")).hexdigest()[:16]
    return f"candidate:{digest}"


def _build_signature(items: list[dict]) -> str:
    return "|".join(sorted(f"{item['dimension']}={item['value']}" for item in items))
