"""Etap C retrieval (architektura §9.2, §15 Etap C): dla kazdej sekcji
szablonu znajduje przez Qdrant fragmenty pasujace do tematu, dociaga pelne
dane z PostgreSQL i buduje TRWALY `context_bundles` (w Etapie B ten sam
pakiet byl efemeryczny - `app/extraction/context.py`).

Zasada groundingu (§9.2): fakt/statement moze byc uzyty tylko jesli jego
dowod lezy w bloku faktycznie znalezionym przez retrieval dla tego tematu -
nie kazdy zatwierdzony fakt danego konceptu jest automatycznie dostepny.

Sekcja bez pokrycia CHOCIAZ JEDNEGO wymaganego tematu dostaje status
'no_data' i NIE wywoluje LLM (§9.1: brak danych to no_data, nie zachetа do
wymyslania) - to jest decyzja podjeta tutaj, przed jakimkolwiek wywolaniem
modelu, nie polegamy na tym, ze model sam powie "nie wiem".
"""

import hashlib
import json
from dataclasses import dataclass, field

from app.config import settings
from app.db.models import (
    Concept,
    ConditionDimension,
    ConditionValue,
    ContextBundle,
    Evidence,
    FactEvidence,
    SourceBlock,
    SourceStatement,
    SourceVisualAsset,
)
from app.generation.eligibility import eligible_facts
from app.indexing.embeddings import embed_texts
from app.indexing.qdrant_client import get_client

# 8 bylo zbyt malo w praktyce (empirycznie na golden-set faktach z Etapu B) -
# blok z jedynym approved faktem dla temperatura_kielkowania wypadal na
# pozycji ~10; falszywe trafienia poza limitem sa nieszkodliwe (odsiewa je
# grounding przez eligible_facts - trafienie bez powiazanego faktu po prostu
# nie tworzy wpisu w kontekscie). Podniesione 20->45 (2026-08-13, decyzja
# uzytkownika) - przy 20 sekcje "general"/bez required_topics czesto miescily
# tylko 1-2 zdania (za malo tekstu, patrz docs/plans) - szersze wyszukiwanie
# daje wiecej materialu do napisania, bez zmiany zasad bezpieczenstwa
# (audyt/grounding bez zmian).
TOP_K = 45


@dataclass
class SectionRetrieval:
    code: str
    status: str  # "has_data" | "no_data"
    llm_context: dict | None = None
    source_set: dict = field(default_factory=dict)


def retrieve_section(db, section: dict, subject) -> SectionRetrieval:
    required_topics = section.get("required_topics") or []
    if required_topics:
        return _retrieve_topics_section(db, section, subject, required_topics)
    return _retrieve_statements_section(db, section, subject)


def _search_block_ids(query_text: str) -> list[int]:
    vector = embed_texts([query_text])[0]
    hits = get_client().search(
        collection_name=settings.qdrant_collection, query_vector=vector, limit=TOP_K
    )
    return [h.payload["source_block_id"] for h in hits]


def _retrieve_topics_section(db, section: dict, subject, required_topics: list) -> SectionRetrieval:
    topics_context: dict[str, dict] = {}
    topics_source_set: dict[str, dict] = {}

    for concept_code in required_topics:
        concept = db.query(Concept).filter_by(workspace_id=subject.workspace_id, code=concept_code).one_or_none()
        if concept is None:
            return SectionRetrieval(code=section["code"], status="no_data")

        query_text = f"{subject.name} {concept.label} {section.get('label', section['code'])}"
        block_ids = [
            bid
            for bid in _search_block_ids(query_text)
            if _is_content_block(db, bid)
        ]

        candidate_facts = eligible_facts(db, subject.id, concept.id)
        grounded_facts = [f for f in candidate_facts if _primary_evidence_block_id(db, f.id) in block_ids]

        if not grounded_facts:
            return SectionRetrieval(code=section["code"], status="no_data")

        bundle_ids = []
        bundles = []
        fact_entries = []
        for fact in grounded_facts:
            block_id = _primary_evidence_block_id(db, fact.id)
            block = db.get(SourceBlock, block_id)
            bundle = get_or_create_context_bundle(db, block)
            bundle_ids.append(bundle.id)
            bundles.append(_bundle_payload(db, bundle))

            evidence = _primary_evidence(db, fact.id)
            fact_entries.append(
                {
                    "id": f"f_{fact.id}",
                    "value": fact.original_value_json,
                    "value_text": fact.original_value_text,
                    "evidence_id": f"e_{evidence.id}",
                    "evidence_quote": evidence.quote_text,
                    "condition_label": _condition_label(db, subject.workspace_id, fact.conditions_json),
                }
            )

        topics_context[concept_code] = {
            "concept_label": concept.label,
            "bundles": bundles,
            "facts": fact_entries,
        }
        topics_source_set[concept_code] = {
            "context_bundle_ids": bundle_ids,
            "fact_ids_offered": [e["id"] for e in fact_entries],
            "evidence_ids_offered": list({e["evidence_id"] for e in fact_entries}),
        }

    db.commit()
    return SectionRetrieval(
        code=section["code"],
        status="has_data",
        llm_context={"topics": topics_context},
        source_set={"topics": topics_source_set},
    )


def _retrieve_statements_section(db, section: dict, subject) -> SectionRetrieval:
    query_text = f"{subject.name} {section.get('label', section['code'])}"
    block_ids = [bid for bid in _search_block_ids(query_text) if _is_content_block(db, bid)]

    statements = (
        db.query(SourceStatement)
        .join(Evidence, Evidence.id == SourceStatement.evidence_id)
        .filter(Evidence.source_block_id.in_(block_ids), SourceStatement.status == "approved")
        .all()
        if block_ids
        else []
    )
    # Odsiewa smieciowe "cytaty" (pojedyncze slowa, tytul strony typu
    # "POMIDORY") - to artefakty ekstrakcji, ktore przeszly przez luzniejsza
    # kontrole cytatu dla statementow bez liczby (patrz docs/plans, sesja
    # 2026-08-13) i wygladaja zenujaco jako "dowod" w Zrodlach (znalezione na
    # zywo 2026-08-14). Prog czysto heurystyczny - realne zdania maja duzo
    # wiecej niz kilka slow.
    statements = [
        s for s in statements
        if len((db.get(Evidence, s.evidence_id).quote_text or "").split()) >= 4
    ]

    if not statements:
        return SectionRetrieval(code=section["code"], status="no_data")

    bundle_ids = []
    bundles = []
    statement_entries = []
    for statement in statements:
        evidence = db.get(Evidence, statement.evidence_id)
        block = db.get(SourceBlock, evidence.source_block_id)
        bundle = get_or_create_context_bundle(db, block)
        bundle_ids.append(bundle.id)
        bundles.append(_bundle_payload(db, bundle))
        statement_entries.append(
            {
                "id": f"s_{statement.id}",
                "text": statement.text,
                "evidence_id": f"e_{evidence.id}",
                "evidence_quote": evidence.quote_text,
                "condition_label": _condition_label(db, subject.workspace_id, statement.conditions_json),
            }
        )

    db.commit()
    return SectionRetrieval(
        code=section["code"],
        status="has_data",
        llm_context={"statements": {"bundles": bundles, "statements": statement_entries}},
        source_set={
            "statements": {
                "context_bundle_ids": bundle_ids,
                "statement_ids_offered": [e["id"] for e in statement_entries],
                "evidence_ids_offered": list({e["evidence_id"] for e in statement_entries}),
            }
        },
    )


def _is_content_block(db, block_id: int) -> bool:
    """Qdrant indeksuje takze table_candidate (app/indexing/sync.py nie
    filtruje block_type) - dla nich Etap B nigdy nie tworzy Evidence/Fact,
    wiec wykluczamy je tutaj, zamiast budowac dla nich bezuzyteczny bundle."""
    block = db.get(SourceBlock, block_id)
    return block is not None and block.block_type != "table_candidate"


def _primary_evidence(db, fact_id: int) -> Evidence | None:
    link = db.query(FactEvidence).filter_by(fact_id=fact_id, role="primary").one_or_none()
    if link is None:
        return None
    return db.get(Evidence, link.evidence_id)


def _primary_evidence_block_id(db, fact_id: int) -> int | None:
    evidence = _primary_evidence(db, fact_id)
    return evidence.source_block_id if evidence else None


def _condition_label(db, workspace_id: int, conditions_json: dict | None) -> str:
    """Czytelna etykieta warunku dla LLM (np. "Pod oslonami") - pusty string
    gdy fakt/statement jest uniwersalny (context_state='not_stated'). Dzieki
    eligible_facts (context_state='unknown' jest tam wykluczone) tutaj
    trafiaja tylko 'not_stated'/'complete', nigdy niejednoznaczne warunki -
    etykieta zawsze jest albo pusta, albo w pelni okreslona.

    Cel: LLM (app/generation/llm.py) MUSI wprost nazwac warunek w tekscie,
    gdy jest niepusty - inaczej fakt warunkowy zostalby przedstawiony jako
    uniwersalny (dokladnie to, przed czym Etap B mial chronic, §7)."""
    conditions_json = conditions_json or {}
    if conditions_json.get("context_state") != "complete":
        return ""

    labels = []
    for item in conditions_json.get("items", []):
        value = (
            db.query(ConditionValue)
            .join(ConditionDimension, ConditionDimension.id == ConditionValue.dimension_id)
            .filter(
                ConditionDimension.workspace_id == workspace_id,
                ConditionDimension.code == item["dimension"],
                ConditionValue.code == item["value"],
            )
            .one_or_none()
        )
        labels.append(value.label if value is not None else f"{item['dimension']}={item['value']}")
    return ", ".join(labels)


def _context_hash(payload: dict) -> str:
    return hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


def get_or_create_context_bundle(db, block: SourceBlock) -> ContextBundle:
    """Trwaly odpowiednik app/extraction/context.py::build_context_bundle.
    Idempotentne po (source_block_id, context_hash) - ponowna generacja na
    niezmienionej tresci reużywa istniejacy wiersz (UniqueConstraint w
    migracji a2a2f229b703)."""
    section = block.section
    heading_path = section.path_json if section else []

    previous_block = None
    next_block = None
    if section is not None:
        previous_block = (
            db.query(SourceBlock)
            .filter(SourceBlock.section_id == section.id, SourceBlock.sequence_no < block.sequence_no)
            .order_by(SourceBlock.sequence_no.desc())
            .first()
        )
        next_block = (
            db.query(SourceBlock)
            .filter(SourceBlock.section_id == section.id, SourceBlock.sequence_no > block.sequence_no)
            .order_by(SourceBlock.sequence_no.asc())
            .first()
        )

    related_visual_asset_ids = [block.visual_asset_id] if block.visual_asset_id else []

    hash_payload = {
        "heading_path": heading_path,
        "current_text": block.text,
        "previous_block_id": previous_block.id if previous_block else None,
        "next_block_id": next_block.id if next_block else None,
        "related_visual_asset_ids": related_visual_asset_ids,
    }
    context_hash = _context_hash(hash_payload)

    existing = (
        db.query(ContextBundle)
        .filter_by(source_block_id=block.id, context_hash=context_hash)
        .one_or_none()
    )
    if existing is not None:
        return existing

    bundle = ContextBundle(
        source_version_id=section.source_version_id,
        source_block_id=block.id,
        section_id=block.section_id,
        heading_path_json=heading_path,
        previous_block_id=previous_block.id if previous_block else None,
        next_block_id=next_block.id if next_block else None,
        related_visual_asset_ids_json=related_visual_asset_ids,
        table_context_json=None,
        locator_json={"source_block_id": block.id},
        context_status="ok",
        context_hash=context_hash,
    )
    db.add(bundle)
    db.flush()
    return bundle


def _bundle_payload(db, bundle: ContextBundle) -> dict:
    """Pakiet w formacie oczekiwanym przez LLM (§9.2: current_text +
    previous_text/next_text + related_visual_caption, nie tylko id-y)."""
    current_block = db.get(SourceBlock, bundle.source_block_id)
    previous_block = db.get(SourceBlock, bundle.previous_block_id) if bundle.previous_block_id else None
    next_block = db.get(SourceBlock, bundle.next_block_id) if bundle.next_block_id else None

    related_visual_caption = None
    if bundle.related_visual_asset_ids_json:
        visual = db.get(SourceVisualAsset, bundle.related_visual_asset_ids_json[0])
        if visual is not None:
            related_visual_caption = visual.caption_text

    return {
        "heading_path": bundle.heading_path_json,
        "current_text": current_block.text if current_block else None,
        "previous_text": previous_block.text if previous_block else None,
        "next_text": next_block.text if next_block else None,
        "related_visual_caption": related_visual_caption,
    }
