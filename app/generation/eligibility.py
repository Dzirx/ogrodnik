"""Etap C: jedyne miejsce prawdy o tym, ktory `Fact` moze byc uzyty do
generowania materialu. Uzywane identycznie przez retrieval (co pokazac LLM)
i audit (co faktycznie wolno zaakceptowac) - inaczej mozliwa jest
niezgodnosc miedzy tym, co model widzial, a tym, co audyt akceptuje.

Kryteria (architektura §6.3, §13 kryterium #15):
- Fact.status == 'approved' (nie candidate/pending_review/rejected/superseded),
- Concept.status == 'approved' (chroni przed uzyciem "new:" konceptow
  candidate - w bazie jest ich 140, wiele spoza slownika startowego),
- Fact nie jest czlonkiem zadnego ConflictGroup ze status='open' (100%
  nierozstrzygnietych konfliktow blokuje uzycie wartosci),
- effective_signature(fact) is not None - wyklucza fakty z
  conditions_json.context_state == 'unknown' (warunek zglosiony w zrodle,
  ale jeszcze niezmapowany na condition_values). Taki fakt jest juz
  approved (samo twierdzenie jest prawdziwe), ale NIE wiemy, czy jest
  uniwersalny czy warunkowy - uzycie go w materiale zgadywaloby to, czego
  system explicite nie wie (§7: nigdy nie zgaduj warunku). Musi najpierw
  przejsc przez condition_review (Etap B) i dostac context_state
  'not_stated'/'complete'.
"""

from sqlalchemy import select

from app.db.models import ConflictGroup, ConflictMember, Concept, Fact
from app.extraction.compare import effective_signature


def eligible_facts(db, subject_id: int, concept_id: int) -> list[Fact]:
    concept = db.get(Concept, concept_id)
    if concept is None or concept.status != "approved":
        return []

    open_conflict_fact_ids = select(ConflictMember.fact_id).join(
        ConflictGroup, ConflictGroup.id == ConflictMember.conflict_group_id
    ).where(ConflictGroup.status == "open")

    facts = (
        db.query(Fact)
        .filter(
            Fact.subject_id == subject_id,
            Fact.concept_id == concept_id,
            Fact.status == "approved",
            Fact.id.not_in(open_conflict_fact_ids),
        )
        .all()
    )
    return [f for f in facts if effective_signature(f) is not None]
