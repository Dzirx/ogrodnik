"""Warstwa mutacji (formularze POST) nad Etapami A-C, budowana bo redaktor
nie korzysta z terminala - `app/api/routers/viewer.py` zostaje wylacznie
odczytem, kazda akcja zapisujaca dane zyje tutaj (docs/plans, "Fundament GUI
redaktora"). Dwa wzorce: szybkie operacje (czysty DB-write, bez LLM) robia
RedirectResponse od razu; dlugie operacje (RQ, do 3600s) enqueue'uja i
przekierowuja na generyczna strone statusu joba /jobs/{id}."""

import os
import tempfile

from fastapi import APIRouter, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from rq.exceptions import NoSuchJobError
from rq.job import Job

from app.cli import _get_or_create_workspace, register_source_version
from app.db.base import SessionLocal
from app.db.models import Fact
from app.extraction.decisions import approve_fact, decide as decide_review_task
from app.generation.template import TEMPLATE_CODE, build_custom_template
from app.ingest.pipeline import build_structure, ingest_source_version
from app.worker.queue import ingest_queue, redis_conn
from app.worker.tasks import extract_facts, generate_document, resolve_conditions, sync_to_qdrant

router = APIRouter()
templates = Jinja2Templates(directory="app/templates")

_VERSION_ACTIONS = {
    "rebuild-structure": (build_structure, 1800),
    "sync-qdrant": (sync_to_qdrant, 1800),
    "extract-facts": (extract_facts, 3600),
    "resolve-conditions": (resolve_conditions, 600),
}


@router.get("/jobs/{job_id}", response_class=HTMLResponse)
def job_status(request: Request, job_id: str, next: str = "/"):
    try:
        job = Job.fetch(job_id, connection=redis_conn)
    except NoSuchJobError:
        raise HTTPException(404, f"zadanie {job_id} nie istnieje")
    status = job.get_status(refresh=True)
    # RQ zwraca JobStatus (enum z mixinem str) - rownosc z "finished" dziala
    # bez zmian, ale {{ status }} w Jinja wolaloby __str__ enuma i pokazalo
    # "JobStatus.FINISHED" redaktorowi; .value daje czysty string do wyswietlenia.
    status = getattr(status, "value", status)
    return templates.TemplateResponse(
        "job_status.html",
        {
            "request": request,
            "job_id": job_id,
            "status": status,
            "error": job.exc_info if status == "failed" else None,
            "next": next,
            "done": status in ("finished", "failed"),
        },
    )


@router.get("/sources/new", response_class=HTMLResponse)
def new_source_form(request: Request):
    return templates.TemplateResponse("source_new.html", {"request": request})


@router.post("/sources")
async def create_source(
    file: UploadFile,
    kind: str = Form(...),
    source_role: str = Form(...),
    title: str = Form(...),
    workspace: str = Form("pomidor"),
    author: str = Form(""),
    publisher: str = Form(""),
):
    suffix = "." + file.filename.rsplit(".", 1)[-1] if file.filename and "." in file.filename else ""
    with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
        tmp.write(await file.read())
        tmp_path = tmp.name
    try:
        version = register_source_version(
            path=tmp_path,
            kind=kind,
            source_role=source_role,
            title=title,
            workspace=workspace,
            author=author or None,
            publisher=publisher or None,
        )
    finally:
        os.unlink(tmp_path)

    job = ingest_queue.enqueue(ingest_source_version, version.id, job_timeout=1800)
    return RedirectResponse(f"/jobs/{job.id}?next=/versions/{version.id}", status_code=303)


@router.post("/versions/{version_id}/actions/{action}")
def version_action(version_id: int, action: str):
    if action not in _VERSION_ACTIONS:
        raise HTTPException(404, f"nieznana akcja: {action}")
    fn, timeout = _VERSION_ACTIONS[action]
    job = ingest_queue.enqueue(fn, version_id, job_timeout=timeout)
    return RedirectResponse(f"/jobs/{job.id}?next=/versions/{version_id}", status_code=303)


@router.post("/review-tasks/{task_id}/decide")
def decide_task(
    task_id: int,
    action: str = Form(...),
    merge_into: str = Form(""),
    keep_fact_id: str = Form(""),
    disjoint_pair_a: str = Form(""),
    disjoint_pair_b: str = Form(""),
    concept_data_type: str = Form(""),
    decided_by: str = Form("redaktor"),
    note: str = Form(""),
    status: str = Form("open"),
    task_type: str = Form(""),
):
    disjoint_pair = (disjoint_pair_a, disjoint_pair_b) if disjoint_pair_a and disjoint_pair_b else None
    error = None
    try:
        decide_review_task(
            task_id=task_id,
            action=action,
            merge_into=merge_into or None,
            keep_fact_id=int(keep_fact_id) if keep_fact_id else None,
            disjoint_pair=disjoint_pair,
            concept_data_type=concept_data_type or None,
            decided_by=decided_by or "redaktor",
            note=note or None,
        )
    except ValueError as exc:
        error = str(exc)

    qs = f"?status={status}" + (f"&task_type={task_type}" if task_type else "")
    if error:
        qs += f"&error={error}"
    return RedirectResponse(f"/review-tasks{qs}", status_code=303)


@router.post("/facts/{fact_id}/approve")
def approve_fact_route(fact_id: int, decided_by: str = Form("redaktor"), note: str = Form("")):
    db = SessionLocal()
    try:
        fact = db.get(Fact, fact_id)
        concept_id = fact.concept_id if fact else None
    finally:
        db.close()

    error = None
    try:
        approve_fact(fact_id, decided_by=decided_by or "redaktor", note=note or None)
    except ValueError as exc:
        error = str(exc)

    if concept_id is None:
        return RedirectResponse("/concepts", status_code=303)
    qs = f"?error={error}" if error else ""
    return RedirectResponse(f"/concepts/{concept_id}/facts{qs}", status_code=303)


@router.post("/materials/generate")
def generate_material(
    template_code: str = Form(TEMPLATE_CODE),
    title: str = Form(""),
    topic_description: str = Form(""),
):
    if topic_description.strip():
        db = SessionLocal()
        try:
            workspace = _get_or_create_workspace(db, "pomidor")
            custom_template = build_custom_template(db, workspace.id, title, topic_description)
        finally:
            db.close()
        job = ingest_queue.enqueue(generate_document, custom_template=custom_template, job_timeout=1800)
    else:
        job = ingest_queue.enqueue(generate_document, template_code, job_timeout=1800)
    return RedirectResponse(f"/jobs/{job.id}?next=/materials", status_code=303)
