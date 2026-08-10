"""Etap C audyt deterministyczny (architektura §9.5): wykonywany PRZED
renderem. Zadny test tutaj nie jest "miekki" - kazde naruszenie blokuje
caly dokument (status=blocked), zgodnie z §9.5 ("nie nalezy wykonywac
automatycznych prob naprawy, ktore moga w razie braku danych dopisac
trescs").

Rowniez re-weryfikuje to, co retrieval.py juz przefiltrowal (status faktu,
przynaleznosc do otwartego konfliktu, status dowodu) - stan bazy mogl sie
zmienic miedzy retrievalem a audytem (np. redaktor otworzyl nowy konflikt w
miedzyczasie). To "defense in depth" wobec enum w app/generation/llm.py, nie
duplikacja bez powodu.
"""

import re

from app.db.models import (
    ConflictGroup,
    ConflictMember,
    Evidence,
    Fact,
    SourceStatement,
)
from app.extraction.compare import effective_signature
from app.generation.render import get_evidence_locator

_SLOT_RE = re.compile(r"\{\{FACT:(f_\d+)\}\}")
_BARE_DIGIT_RE = re.compile(r"\d")


def audit_document(db, document_ir: dict, source_set: dict) -> list[dict]:
    violations: list[dict] = []

    for section in document_ir.get("sections", []):
        code = section["code"]
        blocks = section.get("blocks", [])

        if section["status"] == "no_data":
            if blocks:
                violations.append(
                    {"rule": "no_data_section_has_blocks", "section": code, "detail": "sekcja no_data ma blocks"}
                )
            continue

        offered_facts, offered_evidence, offered_statements = _offered_ids(source_set.get(code, {}))

        for i, block in enumerate(blocks):
            violations.extend(_audit_block(db, code, i, block, offered_facts, offered_evidence, offered_statements))

    return violations


def _offered_ids(section_source_set: dict) -> tuple[set, set, set]:
    fact_ids: set = set()
    evidence_ids: set = set()
    statement_ids: set = set()

    for topic in (section_source_set.get("topics") or {}).values():
        fact_ids.update(topic.get("fact_ids_offered", []))
        evidence_ids.update(topic.get("evidence_ids_offered", []))

    statements_block = section_source_set.get("statements")
    if statements_block:
        statement_ids.update(statements_block.get("statement_ids_offered", []))
        evidence_ids.update(statements_block.get("evidence_ids_offered", []))

    return fact_ids, evidence_ids, statement_ids


def _audit_block(db, section_code: str, index: int, block: dict, offered_facts, offered_evidence, offered_statements) -> list[dict]:
    violations = []
    text = block.get("text_template", "")
    declared_facts = set(block.get("fact_refs", []))
    declared_evidence = set(block.get("evidence_refs", []))
    declared_statements = set(block.get("statement_refs", []))

    slots_in_text = set(_SLOT_RE.findall(text))
    if slots_in_text != declared_facts:
        violations.append(
            {
                "rule": "slot_fact_refs_mismatch",
                "section": section_code,
                "block_index": index,
                "detail": f"sloty w tekscie {sorted(slots_in_text)} != fact_refs {sorted(declared_facts)}",
            }
        )

    bare_text = _SLOT_RE.sub("", text)
    if _BARE_DIGIT_RE.search(bare_text):
        violations.append(
            {"rule": "bare_number_outside_slot", "section": section_code, "block_index": index, "detail": text}
        )

    for fid in declared_facts:
        if fid not in offered_facts:
            violations.append(
                {"rule": "fact_ref_not_offered", "section": section_code, "block_index": index, "detail": fid}
            )
            continue
        violations.extend(_audit_fact_ref(db, section_code, index, fid))

    for eid in declared_evidence:
        if eid not in offered_evidence:
            violations.append(
                {"rule": "evidence_ref_not_offered", "section": section_code, "block_index": index, "detail": eid}
            )
            continue
        violations.extend(_audit_evidence_ref(db, section_code, index, eid))

    for sid in declared_statements:
        if sid not in offered_statements:
            violations.append(
                {"rule": "statement_ref_not_offered", "section": section_code, "block_index": index, "detail": sid}
            )
            continue
        violations.extend(_audit_statement_ref(db, section_code, index, sid))

    if text.strip() and not declared_evidence:
        violations.append(
            {"rule": "factual_block_without_evidence", "section": section_code, "block_index": index, "detail": text}
        )

    signatures = _collect_signatures(db, declared_facts, declared_statements)
    if len(signatures) > 1:
        violations.append(
            {
                "rule": "mixed_conditions_in_block",
                "section": section_code,
                "block_index": index,
                "detail": f"blok miesza fakty/statementy o roznych warunkach: {sorted(signatures)}",
            }
        )

    return violations


def _collect_signatures(db, fact_refs, statement_refs) -> set:
    """Zbiera effective_signature (app/extraction/compare.py) wszystkich
    fact_refs/statement_refs w bloku. Wiecej niz jedna rozna sygnatura w
    JEDNYM bloku oznacza, ze model probuje polaczyc fakty o roznych
    warunkach w jedno stwierdzenie - dokladnie to, przed czym Etap B mial
    chronic (§7). To jest deterministyczna, strukturalna blokada - nie
    zaleznie od tego, czy model *wspomnial* warunek w tekscie (tego nie da
    sie sprawdzic regexem), tylko od tego, ze fizycznie nie moze zmiksowac
    referencji z dwoch roznych kontekstow w jednym akapicie."""
    signatures = set()
    for fact_ref in fact_refs:
        fact = db.get(Fact, int(fact_ref[len("f_") :]))
        if fact is not None:
            sig = effective_signature(fact)
            if sig is not None:
                signatures.add(sig)
    for statement_ref in statement_refs:
        statement = db.get(SourceStatement, int(statement_ref[len("s_") :]))
        if statement is not None:
            sig = effective_signature(statement)
            if sig is not None:
                signatures.add(sig)
    return signatures


def _audit_fact_ref(db, section_code: str, index: int, fact_ref: str) -> list[dict]:
    fact_id = int(fact_ref[len("f_") :])
    fact = db.get(Fact, fact_id)
    if fact is None or fact.status != "approved":
        status = fact.status if fact else "missing"
        return [
            {
                "rule": "fact_not_approved",
                "section": section_code,
                "block_index": index,
                "detail": f"{fact_ref} status={status}",
            }
        ]
    in_open_conflict = (
        db.query(ConflictMember)
        .join(ConflictGroup, ConflictGroup.id == ConflictMember.conflict_group_id)
        .filter(ConflictMember.fact_id == fact_id, ConflictGroup.status == "open")
        .first()
        is not None
    )
    if in_open_conflict:
        return [
            {"rule": "fact_in_open_conflict", "section": section_code, "block_index": index, "detail": fact_ref}
        ]
    return []


def _audit_evidence_ref(db, section_code: str, index: int, evidence_ref: str) -> list[dict]:
    evidence_id = int(evidence_ref[len("e_") :])
    evidence = db.get(Evidence, evidence_id)
    if evidence is None or evidence.evidence_status != "approved":
        status = evidence.evidence_status if evidence else "missing"
        return [
            {
                "rule": "evidence_not_approved",
                "section": section_code,
                "block_index": index,
                "detail": f"{evidence_ref} status={status}",
            }
        ]
    if get_evidence_locator(db, evidence) is None:
        return [
            {
                "rule": "evidence_missing_locator",
                "section": section_code,
                "block_index": index,
                "detail": f"{evidence_ref}: brak strony/slajdu/zakresu czasu (§9.5)",
            }
        ]
    return []


def _audit_statement_ref(db, section_code: str, index: int, statement_ref: str) -> list[dict]:
    statement_id = int(statement_ref[len("s_") :])
    statement = db.get(SourceStatement, statement_id)
    if statement is None or statement.status != "approved":
        status = statement.status if statement else "missing"
        return [
            {
                "rule": "statement_not_approved",
                "section": section_code,
                "block_index": index,
                "detail": f"{statement_ref} status={status}",
            }
        ]
    return []
