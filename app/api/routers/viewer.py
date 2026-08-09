from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, Response
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session

from app.db.base import get_db
from app.db.models import (
    DocumentSection,
    Source,
    SourceBlock,
    SourcePage,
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
