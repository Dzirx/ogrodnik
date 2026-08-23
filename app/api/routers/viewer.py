from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, Response
from fastapi.templating import Jinja2Templates
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.db.base import get_db
from app.db.models import (
    Concept,
    ConditionAlias,
    ConditionDimension,
    ConditionValue,
    ConflictGroup,
    Decision,
    DocumentSection,
    DocumentVersion,
    Evidence,
    Fact,
    FactEvidence,
    ReviewTask,
    Source,
    SourceBlock,
    SourcePage,
    SourceStatement,
    SourceTranscriptSegment,
    SourceVersion,
    Workspace,
)
from app.generation.render import _evidence_source_info, format_value
from app.ingest.storage import download_bytes

# structure_review nie ma tu wpisu - "czy to jest tytul rozdzialu" nigdy nie
# ma zadnej akcji do wykonania w GUI (decide() go nie obsluguje, poprawa
# naglowka nie wplywa na zaden fakt), wiec /review-tasks go w ogole nie
# pokazuje (patrz review_tasks_list). CLI (list-review-tasks --type
# structure_review) nadal dziala dla kogos technicznego.
TASK_TYPE_LABELS = {
    "extraction_review": "Wyciągnięty fakt",
    "condition_review": "Nowy warunek",
    "concept_review": "Nowe pojęcie",
    "conflict_review": "Konflikt wartości",
}

router = APIRouter()
templates = Jinja2Templates(directory="app/templates")


@router.get("/", response_class=HTMLResponse)
def index(request: Request, db: Session = Depends(get_db)):
    workspaces = db.query(Workspace).order_by(Workspace.id).all()
    sources_by_workspace = {
        ws.id: db.query(Source).filter_by(workspace_id=ws.id).order_by(Source.id).all()
        for ws in workspaces
    }
    versions_by_source = {
        source.id: db.query(SourceVersion).filter_by(source_id=source.id).order_by(SourceVersion.id).all()
        for sources in sources_by_workspace.values()
        for source in sources
    }
    return templates.TemplateResponse(
        "index.html",
        {
            "request": request,
            "workspaces": workspaces,
            "sources_by_workspace": sources_by_workspace,
            "versions_by_source": versions_by_source,
        },
    )


@router.get("/versions/{version_id}", response_class=HTMLResponse)
def version_detail(request: Request, version_id: int, db: Session = Depends(get_db)):
    version = db.get(SourceVersion, version_id)
    if version is None:
        raise HTTPException(404, "Wersja nie istnieje")
    source = version.source

    sections = (
        db.query(DocumentSection)
        .filter_by(source_version_id=version_id)
        .order_by(DocumentSection.id)
        .all()
    )
    tree = _build_section_tree(sections)

    pages = None
    segments = None
    if source.kind == "transcript":
        segments = (
            db.query(SourceTranscriptSegment)
            .filter_by(source_version_id=version_id)
            .order_by(SourceTranscriptSegment.sequence_no)
            .all()
        )
    else:
        pages = (
            db.query(SourcePage)
            .filter_by(source_version_id=version_id)
            .order_by(SourcePage.page_index)
            .all()
        )

    return templates.TemplateResponse(
        "version.html",
        {
            "request": request,
            "version": version,
            "source": source,
            "tree": tree,
            "pages": pages,
            "segments": segments,
        },
    )


@router.get("/sections/{section_id}", response_class=HTMLResponse)
def section_detail(request: Request, section_id: int, db: Session = Depends(get_db)):
    section = db.get(DocumentSection, section_id)
    if section is None:
        raise HTTPException(404, "Sekcja nie istnieje")
    blocks = (
        db.query(SourceBlock)
        .filter_by(section_id=section_id)
        .order_by(SourceBlock.sequence_no)
        .all()
    )
    return templates.TemplateResponse(
        "section.html", {"request": request, "section": section, "blocks": blocks}
    )


@router.get("/versions/{version_id}/pages/{page_index}", response_class=HTMLResponse)
def page_detail(request: Request, version_id: int, page_index: int, db: Session = Depends(get_db)):
    page = (
        db.query(SourcePage)
        .filter_by(source_version_id=version_id, page_index=page_index)
        .one_or_none()
    )
    if page is None:
        raise HTTPException(404, "Strona nie istnieje")
    blocks = (
        db.query(SourceBlock).filter_by(page_id=page.id).order_by(SourceBlock.sequence_no).all()
    )
    return templates.TemplateResponse(
        "page.html",
        {"request": request, "page": page, "blocks": blocks, "version_id": version_id},
    )


@router.get("/pages/{page_id}/image")
def page_image(page_id: int, db: Session = Depends(get_db)):
    page = db.get(SourcePage, page_id)
    if page is None or not page.rendered_object_key:
        raise HTTPException(404, "Render strony nie istnieje")
    data = download_bytes(page.rendered_object_key)
    return Response(content=data, media_type="image/png")


REVIEW_TASKS_PAGE_SIZE = 20


@router.get("/review-tasks", response_class=HTMLResponse)
def review_tasks_list(
    request: Request,
    task_type: str | None = None,
    status: str = "open",
    error: str | None = None,
    page: int = 1,
    db: Session = Depends(get_db),
):
    # structure_review wykluczone bezwarunkowo, nawet przy jawnym
    # ?task_type=structure_review w URL - nie ma sensu "slepy" filtr, ktory
    # i tak zwrociłby karty bez zadnej akcji (patrz TASK_TYPE_LABELS).
    query = db.query(ReviewTask).filter(
        ReviewTask.status == status, ReviewTask.task_type != "structure_review"
    )
    if task_type:
        query = query.filter_by(task_type=task_type)

    total_count = query.count()
    total_pages = max(1, -(-total_count // REVIEW_TASKS_PAGE_SIZE))  # ceil division
    page = max(1, min(page, total_pages))
    tasks = (
        query.order_by(ReviewTask.priority.desc(), ReviewTask.id)
        .offset((page - 1) * REVIEW_TASKS_PAGE_SIZE)
        .limit(REVIEW_TASKS_PAGE_SIZE)
        .all()
    )

    # Warunki nie zapisuja skad sie wziely (app/extraction/conditions.py
    # nigdy nie zapisuje statement/evidence przy tworzeniu ReviewTask) -
    # odzyskujemy przyklad + licznik JEDNYM zapytaniem grupujacym dla calej
    # strony na raz, nie per-zadanie (per-zadanie = do 400 pelnych skanow
    # source_statements przy 200 zadaniach na stronie, bo nie ma indeksu na
    # conditions_json).
    condition_task_ids = [t.target_id for t in tasks if t.task_type == "condition_review"]
    condition_codes = (
        [v.code for v in db.query(ConditionValue).filter(ConditionValue.id.in_(condition_task_ids)).all()]
        if condition_task_ids
        else []
    )
    condition_context_by_code: dict[str, dict] = {}
    if condition_codes:
        rows = db.execute(
            text(
                """
                SELECT elem->>'value' AS code, min(s.id) AS example_id, count(*) AS cnt
                FROM source_statements s,
                     jsonb_array_elements(coalesce(s.conditions_json->'items', '[]'::jsonb)) elem
                WHERE elem->>'value' = ANY(:codes)
                GROUP BY elem->>'value'
                """
            ),
            {"codes": condition_codes},
        ).all()
        condition_context_by_code = {r.code: {"example_id": r.example_id, "count": r.cnt} for r in rows}

    # Rozstrzygniete zadania nie pokazywaly NIGDZIE na ekranie, co faktycznie
    # zostalo zdecydowane - trzeba bylo pytac o to na czacie. Jedno zapytanie
    # na cala strone (nie per-zadanie), zgodnie z ta sama dyscyplina co
    # condition_context_by_code powyzej.
    decisions_by_task_id: dict[int, Decision] = {}
    if tasks:
        decisions_by_task_id = {
            d.task_id: d
            for d in db.query(Decision).filter(Decision.task_id.in_([t.id for t in tasks])).all()
        }

    described = [_describe_task(db, t, condition_context_by_code, decisions_by_task_id) for t in tasks]
    response = templates.TemplateResponse(
        "review_tasks.html",
        {
            "request": request,
            "tasks": described,
            "task_type": task_type,
            "status": status,
            "error": error,
            "type_labels": TASK_TYPE_LABELS,
            "page": page,
            "total_pages": total_pages,
            "total_count": total_count,
        },
    )
    # Kolejka zmienia sie po kazdej decyzji - przegladarka nie moze pokazac
    # zapamietanej (cache) wersji przy przelaczaniu miedzy zakladkami.
    response.headers["Cache-Control"] = "no-store"
    return response


def _condition_summary(conditions_json: dict | None) -> str:
    conditions_json = conditions_json or {}
    state = conditions_json.get("context_state")
    items = conditions_json.get("items") or []
    raw_texts = [i.get("raw_text", "?") for i in items]
    if state == "not_stated":
        return "bez warunku (dotyczy zawsze)"
    if state == "complete":
        return "warunek: " + ", ".join(raw_texts) if raw_texts else "warunek (rozpoznany)"
    return "warunek niejasny: „" + ", ".join(raw_texts) + "”" if raw_texts else "warunek niejasny"


def _evidence_context(db: Session, evidence: Evidence) -> dict:
    """Caly akapit (nie tylko wyrwany cytat) + klikalny link do strony
    zrodlowej - bez tego redaktor nie ma jak ocenic wyrwanego fragmentu
    (patrz rozmowa z uzytkownikiem). page_url uzywa ISTNIEJACEJ trasy
    page_detail (ponizej) - zaden nowy routing. Dla transkrypcji (block bez
    page_id) page_url zostaje None - nie ma dzis trasy per-segment do
    podlinkowania, lokalizator zostaje samym tekstem (zakres czasu)."""
    block = db.get(SourceBlock, evidence.source_block_id)
    info = _evidence_source_info(db, evidence)
    page_url = None
    if block is not None and block.page_id:
        page = db.get(SourcePage, block.page_id)
        if page is not None:
            page_url = f"/versions/{page.source_version_id}/pages/{page.page_index}"
    return {
        "source_title": info.get("source_title"),
        "locator": info.get("locator"),
        "page_url": page_url,
        "paragraph": block.text if block is not None else None,
        "quote": evidence.quote_text,
    }


def _fact_display(db: Session, fact: Fact) -> dict:
    primary_link = db.query(FactEvidence).filter_by(fact_id=fact.id, role="primary").one_or_none()
    source_label = "nieznane źródło"
    page_url = None
    quote = None
    paragraph = None
    if primary_link:
        evidence = db.get(Evidence, primary_link.evidence_id)
        if evidence:
            ctx = _evidence_context(db, evidence)
            parts = [p for p in [ctx.get("source_title"), ctx.get("locator")] if p]
            source_label = ", ".join(parts) if parts else source_label
            page_url = ctx.get("page_url")
            quote = ctx.get("quote")
            # Sam cytat (evidence.quote_text) bywa za krotki, zeby redaktor
            # ocenil sens faktu (patrz rozmowa z uzytkownikiem - dotyczy
            # concept_review/conflict_review, ktore dzis pokazuja WYLACZNIE
            # ta tabele, bez wlasnego base["paragraph"] jak
            # extraction_review/condition_review) - dolaczamy caly akapit.
            paragraph = ctx.get("paragraph")
    return {
        "id": fact.id,
        "value_str": format_value(fact.original_value_json, fact.original_value_text),
        "condition_str": _condition_summary(fact.conditions_json),
        "source_label": source_label,
        "page_url": page_url,
        "quote": quote,
        "paragraph": paragraph,
    }


def _describe_task(
    db: Session, task: ReviewTask, condition_context_by_code: dict[str, dict], decisions_by_task_id: dict[int, Decision]
) -> dict:
    """Zamienia surowy ReviewTask (kody, question_json) na zdania po polsku,
    zrozumiale dla redaktora bez wiedzy technicznej - patrz rozmowa z
    uzytkownikiem: interfejs sam musi byc zrozumialy, nie tylko wytlumaczony
    na czacie. structure_review nie ma tu gałęzi - review_tasks_list go
    wyklucza z zapytania, wiec nigdy tu nie trafia."""
    base = {
        "id": task.id,
        "task_type": task.task_type,
        "type_label": TASK_TYPE_LABELS.get(task.task_type, task.task_type),
        "headline": None,
        "detail": None,
        "paragraph": None,
        "book_title": None,
        "locator": None,
        "page_url": None,
        "reason": None,
        "facts": [],
        "classification": None,
        "note": None,
        "occurrence_count": None,
        "outcome": None,
    }
    decision = decisions_by_task_id.get(task.id)

    if task.task_type == "extraction_review":
        statement = db.get(SourceStatement, task.target_id)
        base["headline"] = "Sprawdź ten fragment wyciągnięty z tekstu:"
        base["detail"] = statement.text if statement is not None else task.question_json.get("evidence_quote", "?")
        base["reason"] = task.question_json.get("reason")
        if statement is not None and statement.evidence_id:
            evidence = db.get(Evidence, statement.evidence_id)
            if evidence is not None:
                ctx = _evidence_context(db, evidence)
                base["book_title"] = ctx["source_title"]
                base["locator"] = ctx["locator"]
                base["page_url"] = ctx["page_url"]
                base["paragraph"] = ctx["paragraph"]
        if decision is not None:
            base["outcome"] = (
                "Zatwierdzono ten fragment jako prawdziwy fakt."
                if decision.decision_type == "approve_statement"
                else "Odrzucono ten fragment."
            )
        elif statement is not None and statement.status in ("approved", "rejected"):
            base["outcome"] = (
                "Zatwierdzono ten fragment jako prawdziwy fakt."
                if statement.status == "approved"
                else "Odrzucono ten fragment."
            )
        return base

    if task.task_type == "condition_review":
        value = db.get(ConditionValue, task.target_id)
        dimension = db.get(ConditionDimension, value.dimension_id) if value else None
        raw_text = task.question_json.get("raw_text", value.label if value else "?")
        base["headline"] = f"AI napotkało nowe określenie warunku: „{raw_text}”"
        base["note"] = f"Kategoria: {dimension.label}" if dimension else None
        # Przyklad ilustracyjny, NIE jedyne miejsce wystapienia - ta sama
        # fraza moze pojawic sie w wielu miejscach (occurrence_count mowi
        # ile), a ConditionValue.code jest unikalny tylko per (dimension_id,
        # code) - w rzadkim przypadku tej samej frazy w dwoch dimensions,
        # przyklad moze pochodzic z innej kategorii. Akceptowalne, bo to
        # tylko podglad dla redaktora, nie wplywa na zapis zadnych danych.
        found = condition_context_by_code.get(value.code) if value is not None else None
        if found is not None:
            example = db.get(SourceStatement, found["example_id"])
            base["occurrence_count"] = found["count"]
            if example is not None and example.evidence_id:
                evidence = db.get(Evidence, example.evidence_id)
                if evidence is not None:
                    ctx = _evidence_context(db, evidence)
                    base["book_title"] = ctx["source_title"]
                    base["locator"] = ctx["locator"]
                    base["page_url"] = ctx["page_url"]
                    base["paragraph"] = ctx["paragraph"]
        if decision is not None:
            if decision.decision_type == "reject_condition_value":
                base["outcome"] = "Odrzucono — uznano, że to nie jest warunek uprawy."
            elif decision.decision_type == "confirm_condition_value":
                base["outcome"] = "Zatwierdzono jako nowy, samodzielny warunek."
            elif decision.decision_type == "merge_condition_alias":
                target = db.get(ConditionValue, decision.payload_json.get("target_value_id"))
                base["outcome"] = (
                    f"Scalono z już znanym warunkiem: „{target.label}”." if target else "Scalono z już znanym warunkiem."
                )
        elif value is not None and value.status in ("approved", "rejected", "superseded"):
            # Historyczne wpisy bez zapisanej Decision (sprzed tego mechanizmu)
            # - fallback na aktualny status samej wartosci, zeby ekran nie
            # udawal, ze nic sie nie stalo.
            if value.status == "rejected":
                base["outcome"] = "Odrzucono — uznano, że to nie jest warunek uprawy."
            elif value.status == "approved":
                base["outcome"] = "Zatwierdzono jako nowy, samodzielny warunek."
            else:
                alias = (
                    db.query(ConditionAlias)
                    .filter_by(dimension_id=value.dimension_id, alias_text=raw_text)
                    .one_or_none()
                )
                target = db.get(ConditionValue, alias.value_id) if alias else None
                base["outcome"] = (
                    f"Scalono z już znanym warunkiem: „{target.label}”." if target else "Scalono z już znanym warunkiem."
                )
        return base

    if task.task_type == "concept_review":
        concept = db.get(Concept, task.target_id)
        label = concept.label if concept else task.question_json.get("label", "?")
        base["headline"] = f"AI zaproponowało nowe pojęcie słownikowe: „{label}”"
        if concept is not None:
            fact_count = db.query(Fact).filter_by(concept_id=concept.id).count()
            base["occurrence_count"] = fact_count
            base["note"] = (
                f"Typ danych: {concept.data_type} — pokazano 5 z {fact_count} przypisanych faktów"
                if fact_count > 5
                else f"Typ danych: {concept.data_type}"
            )
            base["facts"] = [
                _fact_display(db, f)
                for f in db.query(Fact).filter_by(concept_id=concept.id).order_by(Fact.id).limit(5).all()
            ]
        if decision is not None:
            if decision.decision_type == "reject_concept":
                base["outcome"] = "Odrzucono — uznano, że to nie jest mierzalna wielkość."
            elif decision.decision_type in ("approve_concept", "approve_concept_via_merge"):
                base["outcome"] = "Zatwierdzono jako nowe, samodzielne pojęcie."
            elif decision.decision_type == "merge_concept_alias":
                target = db.get(Concept, decision.payload_json.get("target_concept_id"))
                base["outcome"] = (
                    f"Scalono z już znanym pojęciem: „{target.label}”." if target else "Scalono z już znanym pojęciem."
                )
        return base

    if task.task_type == "conflict_review":
        group = db.get(ConflictGroup, task.target_id)
        classification = task.question_json.get("classification")
        fact_ids = task.question_json.get("fact_ids", [])
        facts = [_fact_display(db, f) for f in db.query(Fact).filter(Fact.id.in_(fact_ids)).all()]
        concept = db.get(Concept, group.concept_id) if group else None
        concept_label = concept.label if concept else "tego samego pojęcia"
        if classification == "unknown_context":
            base["headline"] = f"Kilka faktów o „{concept_label}” ma niejasny warunek — nie wiadomo, czy dotyczą tej samej sytuacji."
        elif classification == "real_conflict":
            base["headline"] = f"Źródła podają RÓŻNE wartości dla „{concept_label}” w tej samej sytuacji:"
        else:
            base["headline"] = f"Źródła podają różne wartości dla „{concept_label}” w różnych warunkach:"
        base["facts"] = facts
        base["classification"] = classification
        if decision is not None:
            if decision.decision_type == "dismiss_conflict_review":
                base["outcome"] = "Odłożono bez decyzji."
            elif decision.decision_type == "resolve_conflict_keep_fact":
                base["outcome"] = "Wybrano jedną z wartości jako poprawną, resztę odrzucono."
            elif decision.decision_type == "mark_conditions_disjoint":
                pair = decision.payload_json.get("pair", [])
                base["outcome"] = f"Oznaczono jako różne sytuacje: {', '.join(pair)}."
        return base

    base["headline"] = task.question_json
    return base


@router.get("/concepts", response_class=HTMLResponse)
def concepts_list(request: Request, db: Session = Depends(get_db)):
    concepts = db.query(Concept).order_by(Concept.code).all()
    fact_counts = {
        concept.id: db.query(Fact).filter_by(concept_id=concept.id).count() for concept in concepts
    }
    return templates.TemplateResponse(
        "concepts.html", {"request": request, "concepts": concepts, "fact_counts": fact_counts}
    )


@router.get("/concepts/{concept_id}/facts", response_class=HTMLResponse)
def concept_facts(request: Request, concept_id: int, db: Session = Depends(get_db)):
    concept = db.get(Concept, concept_id)
    if concept is None:
        raise HTTPException(404, "Koncept nie istnieje")

    facts = db.query(Fact).filter_by(concept_id=concept_id).order_by(Fact.id).all()
    fact_rows = []
    for fact in facts:
        statement = db.get(SourceStatement, fact.source_statement_id)
        evidence_ids = [
            fe.evidence_id for fe in db.query(FactEvidence).filter_by(fact_id=fact.id).all()
        ]
        evidences = db.query(Evidence).filter(Evidence.id.in_(evidence_ids)).all()
        locators = []
        for ev in evidences:
            block = db.get(SourceBlock, ev.source_block_id)
            page = db.get(SourcePage, block.page_id) if block and block.page_id else None
            locators.append({"evidence": ev, "page": page})
        fact_rows.append({"fact": fact, "statement": statement, "locators": locators})

    return templates.TemplateResponse(
        "concept_facts.html", {"request": request, "concept": concept, "fact_rows": fact_rows}
    )


@router.get("/materials", response_class=HTMLResponse)
def materials_list(request: Request, db: Session = Depends(get_db)):
    versions = db.query(DocumentVersion).order_by(DocumentVersion.id.desc()).limit(100).all()
    return templates.TemplateResponse("materials.html", {"request": request, "versions": versions})


@router.get("/materials/{document_version_id}", response_class=HTMLResponse)
def material_detail(request: Request, document_version_id: int, db: Session = Depends(get_db)):
    version = db.get(DocumentVersion, document_version_id)
    if version is None:
        raise HTTPException(404, "Wersja materiału nie istnieje")

    violations = None
    sections = None
    if version.status == "blocked":
        violations = version.document_ir_json.get("violations", [])
    else:
        sections = [_render_section_for_view(db, s) for s in version.document_ir_json.get("sections", [])]

    return templates.TemplateResponse(
        "material_detail.html",
        {"request": request, "version": version, "sections": sections, "violations": violations},
    )


@router.get("/materials/{document_version_id}/pdf")
def material_pdf(document_version_id: int, db: Session = Depends(get_db)):
    version = db.get(DocumentVersion, document_version_id)
    if version is None or not version.generated_pdf_object_key:
        raise HTTPException(404, "PDF dla tej wersji nie istnieje")
    data = download_bytes(version.generated_pdf_object_key)
    return Response(content=data, media_type="application/pdf")


def _render_section_for_view(db: Session, section: dict) -> dict:
    blocks = []
    for block in section.get("blocks", []):
        evidence_ids = [int(ref[len("e_") :]) for ref in block.get("evidence_refs", [])]
        evidences = db.query(Evidence).filter(Evidence.id.in_(evidence_ids)).all()
        locators = []
        for ev in evidences:
            block_row = db.get(SourceBlock, ev.source_block_id)
            page = db.get(SourcePage, block_row.page_id) if block_row and block_row.page_id else None
            locators.append({"evidence": ev, "page": page})

        text = block.get("text_template", "")
        for fact_ref in block.get("fact_refs", []):
            fact = db.get(Fact, int(fact_ref[len("f_") :]))
            if fact is not None:
                text = text.replace(
                    "{{FACT:" + fact_ref + "}}", format_value(fact.original_value_json, fact.original_value_text)
                )
        blocks.append({"text": text, "locators": locators})

    return {"code": section["code"], "status": section["status"], "blocks": blocks}


def _build_section_tree(sections: list[DocumentSection]) -> list[dict]:
    by_id = {section.id: {"section": section, "children": []} for section in sections}
    roots = []
    for section in sections:
        node = by_id[section.id]
        if section.parent_section_id and section.parent_section_id in by_id:
            by_id[section.parent_section_id]["children"].append(node)
        else:
            roots.append(node)
    return roots
