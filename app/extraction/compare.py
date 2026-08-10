"""Etap 7 (architektura, sekcja 7.1): bezpieczne porownywanie faktow.

Porownujemy WYLACZNIE facts.status == 'approved'. Zadna tolerancja liczbowa
jako domyslne scalanie (§7.3) - porownanie wartosci jest zawsze dokladne.
Wynik trafia do conflict_groups; review_task powstaje tylko gdy wymaga
decyzji (real_conflict, needs_review, unknown_context - jedno zadanie
niezaleznie od liczby faktow, kryterium akceptacji #8).
"""

from itertools import combinations

from app.db.base import SessionLocal
from app.db.models import (
    ComparisonRun,
    ConflictGroup,
    ConflictMember,
    Decision,
    Fact,
    ReviewTask,
)

ALGORITHM_VERSION = "b7-v1"


def compare_facts(subject_id: int, concept_id: int) -> dict:
    db = SessionLocal()
    try:
        facts = (
            db.query(Fact)
            .filter_by(subject_id=subject_id, concept_id=concept_id, status="approved")
            .all()
        )
        if len(facts) < 2:
            return {
                "comparison_run_id": None,
                "classification_counts": {},
                "note": "mniej niz 2 zatwierdzone fakty - nie ma czego porownywac",
            }

        run = ComparisonRun(subject_id=subject_id, concept_id=concept_id, algorithm_version=ALGORITHM_VERSION)
        db.add(run)
        db.flush()

        unknown_facts = [f for f in facts if effective_signature(f) is None]
        signed_facts = [f for f in facts if effective_signature(f) is not None]

        groups: dict[str, list[Fact]] = {}
        for f in signed_facts:
            groups.setdefault(effective_signature(f), []).append(f)

        counts: dict[str, int] = {}

        if unknown_facts:
            _create_group(db, run, subject_id, concept_id, "unknown_context", "unknown", unknown_facts, create_task=True)
            counts["unknown_context"] = len(unknown_facts)

        for group_facts in groups.values():
            if len(group_facts) < 2:
                continue  # jeden fakt w tym kontekscie - nic do porownania w tej grupie
            if _all_same_value(group_facts):
                _create_group(db, run, subject_id, concept_id, "same_value", "complete", group_facts, create_task=False)
                counts["same_value"] = counts.get("same_value", 0) + len(group_facts)
            else:
                _create_group(db, run, subject_id, concept_id, "real_conflict", "complete", group_facts, create_task=True)
                counts["real_conflict"] = counts.get("real_conflict", 0) + len(group_facts)

        for sig_a, sig_b in combinations(groups.keys(), 2):
            facts_a, facts_b = groups[sig_a], groups[sig_b]
            if _value_keys(facts_a) == _value_keys(facts_b) and len(_value_keys(facts_a)) == 1:
                continue  # rozne konteksty, ta sama wartosc - nic do rozstrzygania

            classification = "conditional_variants" if _is_explicitly_disjoint(db, sig_a, sig_b) else "needs_review"
            _create_group(
                db, run, subject_id, concept_id, classification, "complete",
                facts_a + facts_b, create_task=(classification == "needs_review"),
            )
            counts[classification] = counts.get(classification, 0) + len(facts_a) + len(facts_b)

        db.commit()
        return {"comparison_run_id": run.id, "classification_counts": counts}
    finally:
        db.close()


def effective_signature(fact: Fact) -> str | None:
    """Publiczna - reuzywana przez Etap C (app/generation/eligibility.py,
    audit.py) do tej samej decyzji: "not_stated" jest uniwersalne (sygnatura
    ""), "complete" ma konkretny warunek, "unknown"/"partial" (None) nie moze
    byc uzyte - ani do porownania (tutaj), ani do generowania (Etap C)."""
    conditions = fact.conditions_json or {}
    state = conditions.get("context_state")
    if state == "not_stated":
        return ""
    if state == "complete":
        return conditions.get("context_signature") or ""
    return None  # unknown | partial


def _value_key(fact: Fact) -> tuple:
    v = fact.original_value_json or {}
    t = v.get("type")
    if t == "scalar":
        return (t, v.get("value"), v.get("unit"))
    if t == "range":
        return (t, v.get("min"), v.get("max"), v.get("unit"))
    if t == "ratio":
        return (t, v.get("left"), v.get("right"), v.get("unit"))
    return (t, v.get("value"))


def _value_keys(facts: list[Fact]) -> set:
    return {_value_key(f) for f in facts}


def _all_same_value(facts: list[Fact]) -> bool:
    return len(_value_keys(facts)) == 1


def _is_explicitly_disjoint(db, signature_a: str, signature_b: str) -> bool:
    """Rozlacznosc TYLKO ze znanej relacji w slowniku - decision typu
    mark_conditions_disjoint z payload_json={"pair": ["dim=val1","dim=val2"]}
    (§7.1: "wymaga znanej relacji w slowniku albo decyzji redaktora")."""
    pairs_a = set(signature_a.split("|")) if signature_a else set()
    pairs_b = set(signature_b.split("|")) if signature_b else set()
    if not pairs_a or not pairs_b:
        return False

    decisions = db.query(Decision).filter_by(decision_type="mark_conditions_disjoint").all()
    for d in decisions:
        marked = set(d.payload_json.get("pair", []))
        if len(marked) != 2:
            continue
        one_in_a = marked & pairs_a
        one_in_b = marked & pairs_b
        if one_in_a and one_in_b and one_in_a != one_in_b:
            return True
    return False


def _create_group(db, run, subject_id, concept_id, classification, context_state, facts, create_task) -> ConflictGroup:
    group = ConflictGroup(
        comparison_run_id=run.id,
        subject_id=subject_id,
        concept_id=concept_id,
        classification=classification,
        context_state=context_state,
        status="open" if create_task else "resolved",
    )
    db.add(group)
    db.flush()
    for f in facts:
        db.add(ConflictMember(conflict_group_id=group.id, fact_id=f.id))
    if create_task:
        db.add(
            ReviewTask(
                task_type="conflict_review",
                target_type="conflict_group",
                target_id=group.id,
                question_json={"classification": classification, "fact_ids": [f.id for f in facts]},
            )
        )
    return group
