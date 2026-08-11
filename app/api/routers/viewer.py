from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, Response
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session

from app.db.base import get_db
from app.db.models import (
    Concept,
    ConditionDimension,
    ConditionValue,
    ConflictGroup,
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

TASK_TYPE_LABELS = {
    "structure_review": "Struktura dokumentu",
    "extraction_review": "Wyciągnięty fakt",
    "condition_review": "Nowy warunek",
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


@router.get("/review-tasks", response_class=HTMLResponse)
def review_tasks_list(
    request: Request,
    task_type: str | None = None,
    status: str = "open",
    error: str | None = None,
    db: Session = Depends(get_db),
):
    query = db.query(ReviewTask).filter_by(status=status)
    if task_type:
        query = query.filter_by(task_type=task_type)
    tasks = query.order_by(ReviewTask.id).limit(200).all()
    described = [_describe_task(db, t) for t in tasks]
    return templates.TemplateResponse(
        "review_tasks.html",
        {
            "request": request,
            "tasks": described,
            "task_type": task_type,
            "status": status,
            "error": error,
            "type_labels": TASK_TYPE_LABELS,
        },
    )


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


def _fact_display(db: Session, fact: Fact) -> dict:
    concept = db.get(Concept, fact.concept_id) if fact.concept_id else None
    primary_link = db.query(FactEvidence).filter_by(fact_id=fact.id, role="primary").one_or_none()
    source_label = "nieznane źródło"
    if primary_link:
        evidence = db.get(Evidence, primary_link.evidence_id)
        if evidence:
            info = _evidence_source_info(db, evidence)
            parts = [p for p in [info.get("source_title"), info.get("locator")] if p]
            source_label = ", ".join(parts) if parts else source_label
    return {
        "id": fact.id,
        "value_str": format_value(fact.original_value_json, fact.original_value_text),
        "condition_str": _condition_summary(fact.conditions_json),
        "source_label": source_label,
    }


def _describe_task(db: Session, task: ReviewTask) -> dict:
    """Zamienia surowy ReviewTask (kody, question_json) na zdania po polsku,
    zrozumiale dla redaktora bez wiedzy technicznej - patrz rozmowa z
    uzytkownikiem: interfejs sam musi byc zrozumialy, nie tylko wytlumaczony
    na czacie."""
    base = {
        "id": task.id,
        "task_type": task.task_type,
        "type_label": TASK_TYPE_LABELS.get(task.task_type, task.task_type),
        "headline": None,
        "detail": None,
        "book_title": None,
        "locator": None,
        "reason": None,
        "facts": [],
        "classification": None,
        "note": None,
    }

    if task.task_type == "structure_review":
        section = db.get(DocumentSection, task.target_id)
        book_title = None
        if section is not None:
            version = db.get(SourceVersion, section.source_version_id)
            book_title = version.source.title if version else None
        title = section.title if section is not None else task.question_json.get("title", "?")
        base["headline"] = f"Czy to jest tytuł rozdziału w książce „{book_title}”?" if book_title else "Czy to jest tytuł rozdziału?"
        base["detail"] = title
        base["book_title"] = book_title
        return base

    if task.task_type == "extraction_review":
        statement = db.get(SourceStatement, task.target_id)
        book_title, locator = None, None
        if statement is not None and statement.evidence_id:
            evidence = db.get(Evidence, statement.evidence_id)
            if evidence:
                info = _evidence_source_info(db, evidence)
                book_title, locator = info.get("source_title"), info.get("locator")
        base["headline"] = "Sprawdź ten fragment wyciągnięty z tekstu:"
        base["detail"] = statement.text if statement is not None else task.question_json.get("evidence_quote", "?")
        base["book_title"] = book_title
        base["locator"] = locator
        base["reason"] = task.question_json.get("reason")
        return base

    if task.task_type == "condition_review":
        value = db.get(ConditionValue, task.target_id)
        dimension = db.get(ConditionDimension, value.dimension_id) if value else None
        raw_text = task.question_json.get("raw_text", value.label if value else "?")
        base["headline"] = f"AI napotkało nowe określenie warunku: „{raw_text}”"
        base["note"] = f"Kategoria: {dimension.label}" if dimension else None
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
