from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, Response
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session

from app.db.base import get_db
from app.db.models import (
    Concept,
    DocumentSection,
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
from app.ingest.storage import download_bytes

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
    db: Session = Depends(get_db),
):
    query = db.query(ReviewTask).filter_by(status=status)
    if task_type:
        query = query.filter_by(task_type=task_type)
    tasks = query.order_by(ReviewTask.id).limit(200).all()
    return templates.TemplateResponse(
        "review_tasks.html",
        {"request": request, "tasks": tasks, "task_type": task_type, "status": status},
    )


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
