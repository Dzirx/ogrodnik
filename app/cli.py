import argparse
import sys
import time

from rq.job import Job

from app.db.base import SessionLocal
from app.db.models import Source, SourceVersion, Workspace
from app.ingest.pdf import sha256_file
from app.ingest.storage import ensure_bucket, upload_bytes
from app.ingest.pipeline import build_structure
from app.worker.queue import ingest_queue
from app.extraction.compare import compare_facts
from app.extraction.decisions import approve_fact
from app.extraction.decisions import auto_approve_facts_with_verified_number
from app.extraction.decisions import auto_approve_pending_concepts
from app.extraction.decisions import auto_approve_pending_condition_values
from app.extraction.decisions import auto_approve_qualitative_statements
from app.extraction.decisions import auto_approve_text_value_facts
from app.extraction.decisions import backfill_concept_review_tasks
from app.extraction.decisions import backfill_evidence_status
from app.extraction.decisions import decide as decide_review_task
from app.extraction.decisions import list_review_tasks
from app.worker.tasks import (
    extract_facts,
    generate_document,
    ingest_source_version,
    resolve_conditions,
    sync_to_qdrant,
)


def _get_or_create_workspace(db, name: str) -> Workspace:
    workspace = db.query(Workspace).filter_by(name=name).one_or_none()
    if workspace is None:
        workspace = Workspace(name=name)
        db.add(workspace)
        db.commit()
    return workspace


def _wait_for_job(job: Job, poll_interval: float = 1.0) -> Job:
    while job.get_status(refresh=True) in ("queued", "started", "deferred", "scheduled"):
        time.sleep(poll_interval)
    return job


def register_source_version(
    path: str,
    kind: str,
    source_role: str,
    title: str,
    workspace: str = "pomidor",
    author: str | None = None,
    publisher: str | None = None,
) -> SourceVersion:
    """Rejestruje source+source_version i wysyla plik do MinIO, bez
    enqueue/wait na ingest. Uzywane przez register_and_ingest (CLI, ktore
    dokleja enqueue+wait) oraz przez GUI (app/api/routers/editor.py), gdzie
    czekanie synchroniczne na jobie do 1800s w request-response HTTP nie
    wchodzi w gre - GUI enqueue'uje samo i przekierowuje na strone statusu."""
    db = SessionLocal()
    try:
        ws = _get_or_create_workspace(db, workspace)

        source = Source(
            workspace_id=ws.id,
            kind=kind,
            title=title,
            author=author,
            publisher=publisher,
            source_role=source_role,
            rights_status="confirmed",
        )
        db.add(source)
        db.commit()

        sha256 = sha256_file(path)
        with open(path, "rb") as f:
            original_bytes = f.read()

        ext = path.rsplit(".", 1)[-1]
        object_key = f"sources/{source.id}/original.{ext}"
        ensure_bucket()
        upload_bytes(object_key, original_bytes)

        version = SourceVersion(source_id=source.id, sha256=sha256, object_key=object_key)
        db.add(version)
        db.commit()
        db.refresh(version)
        return version
    finally:
        db.close()


def register_and_ingest(
    path: str,
    kind: str,
    source_role: str,
    title: str,
    workspace: str = "pomidor",
    author: str | None = None,
    publisher: str | None = None,
) -> bool:
    """Rejestruje source+source_version, wysyla do kolejki 'ingest' i czeka
    na wynik. Uzywane przez CLI ingest-file oraz scripts/seed_sources.py.
    Zwraca True, jesli ingest zakonczyl sie statusem 'done'."""
    version = register_source_version(
        path=path,
        kind=kind,
        source_role=source_role,
        title=title,
        workspace=workspace,
        author=author,
        publisher=publisher,
    )
    print(
        f"Zarejestrowano source_id={version.source_id} source_version_id={version.id}; "
        f"wysylam do kolejki 'ingest'..."
    )

    job = ingest_queue.enqueue(ingest_source_version, version.id, job_timeout=1800)
    job = _wait_for_job(job)

    db = SessionLocal()
    try:
        version = db.get(SourceVersion, version.id)
        print(f"Status ingestu: {version.extraction_status} (job={job.get_status()})")
        if job.get_status() == "failed":
            print(job.exc_info, file=sys.stderr)
        return version.extraction_status == "done"
    finally:
        db.close()


def ingest_file(args: argparse.Namespace) -> int:
    ok = register_and_ingest(
        path=args.path,
        kind=args.kind,
        source_role=args.source_role,
        title=args.title,
        workspace=args.workspace,
        author=args.author,
        publisher=args.publisher,
    )
    return 0 if ok else 1


def rebuild_structure(args: argparse.Namespace) -> int:
    job = ingest_queue.enqueue(build_structure, args.source_version_id, job_timeout=1800)
    job = _wait_for_job(job)
    print(f"rebuild-structure zakonczony: job={job.get_status()}")
    if job.get_status() == "failed":
        print(job.exc_info, file=sys.stderr)
        return 1
    return 0


def sync_qdrant(args: argparse.Namespace) -> int:
    job = ingest_queue.enqueue(sync_to_qdrant, args.source_version_id, job_timeout=1800)
    job = _wait_for_job(job)
    print(f"sync-qdrant zakonczony: job={job.get_status()}")
    if job.get_status() == "failed":
        print(job.exc_info, file=sys.stderr)
        return 1
    return 0


def extract_facts_cmd(args: argparse.Namespace) -> int:
    job = ingest_queue.enqueue(extract_facts, args.source_version_id, job_timeout=3600)
    job = _wait_for_job(job)
    print(f"extract-facts zakonczony: job={job.get_status()}")
    if job.get_status() == "failed":
        print(job.exc_info, file=sys.stderr)
        return 1
    return 0


def resolve_conditions_cmd(args: argparse.Namespace) -> int:
    job = ingest_queue.enqueue(resolve_conditions, args.source_version_id, job_timeout=600)
    job = _wait_for_job(job)
    print(f"resolve-conditions zakonczony: job={job.get_status()}")
    if job.get_status() == "failed":
        print(job.exc_info, file=sys.stderr)
        return 1
    return 0


def list_review_tasks_cmd(args: argparse.Namespace) -> int:
    tasks = list_review_tasks(task_type=args.type, status=args.status, limit=args.limit)
    if not tasks:
        print("Brak zadan spelniajacych kryteria.")
        return 0
    for t in tasks:
        print(f"#{t['id']} [{t['task_type']}] {t['target_type']}={t['target_id']} question={t['question']}")
    return 0


def decide_cmd(args: argparse.Namespace) -> int:
    try:
        summary = decide_review_task(
            task_id=args.task_id,
            action=args.action,
            merge_into=args.merge_into,
            decided_by=args.decided_by,
            note=args.note,
        )
    except ValueError as exc:
        print(f"BLAD: {exc}", file=sys.stderr)
        return 1
    print(summary)
    return 0


def approve_fact_cmd(args: argparse.Namespace) -> int:
    try:
        summary = approve_fact(args.fact_id, decided_by=args.decided_by, note=args.note)
    except ValueError as exc:
        print(f"BLAD: {exc}", file=sys.stderr)
        return 1
    print(summary)
    return 0


def backfill_evidence_status_cmd(args: argparse.Namespace) -> int:
    updated = backfill_evidence_status()
    print(f"backfill-evidence-status: skorygowano {updated} wierszy evidence")
    return 0


def auto_approve_qualitative_statements_cmd(args: argparse.Namespace) -> int:
    updated = auto_approve_qualitative_statements()
    print(f"auto-approve-qualitative-statements: zatwierdzono {updated} statementow")
    return 0


def auto_approve_facts_with_verified_number_cmd(args: argparse.Namespace) -> int:
    updated = auto_approve_facts_with_verified_number()
    print(f"auto-approve-facts-verified-number: zatwierdzono {updated} faktow")
    return 0


def auto_approve_text_value_facts_cmd(args: argparse.Namespace) -> int:
    updated = auto_approve_text_value_facts()
    print(f"auto-approve-text-value-facts: zatwierdzono {updated} faktow")
    return 0


def auto_approve_pending_concepts_cmd(args: argparse.Namespace) -> int:
    updated = auto_approve_pending_concepts()
    print(f"auto-approve-pending-concepts: zatwierdzono {updated} pojec")
    return 0


def auto_approve_pending_condition_values_cmd(args: argparse.Namespace) -> int:
    result = auto_approve_pending_condition_values()
    print(f"auto-approve-pending-condition-values: {result}")
    return 0


def backfill_concept_review_cmd(args: argparse.Namespace) -> int:
    result = backfill_concept_review_tasks(min_fact_count=args.min_facts)
    print(f"backfill-concept-review: {result}")
    return 0


def compare_facts_cmd(args: argparse.Namespace) -> int:
    from app.db.models import Concept, Subject

    db = SessionLocal()
    try:
        subject = db.query(Subject).filter_by(name=args.subject).one_or_none()
        concept = db.query(Concept).filter_by(code=args.concept).one_or_none()
        if subject is None:
            print(f"BLAD: subject '{args.subject}' nie istnieje", file=sys.stderr)
            return 1
        if concept is None:
            print(f"BLAD: concept '{args.concept}' nie istnieje", file=sys.stderr)
            return 1
        subject_id, concept_id = subject.id, concept.id
    finally:
        db.close()

    result = compare_facts(subject_id, concept_id)
    print(result)
    return 0


def generate_document_cmd(args: argparse.Namespace) -> int:
    job = ingest_queue.enqueue(generate_document, args.template, job_timeout=1800)
    job = _wait_for_job(job)
    print(f"generate-document zakonczony: job={job.get_status()}")
    if job.get_status() == "failed":
        print(job.exc_info, file=sys.stderr)
        return 1
    print(f"document_version_id={job.result}")
    return 0


def list_document_versions_cmd(args: argparse.Namespace) -> int:
    from app.db.models import DocumentVersion

    db = SessionLocal()
    try:
        versions = db.query(DocumentVersion).order_by(DocumentVersion.id.desc()).limit(args.limit).all()
        if not versions:
            print("Brak wygenerowanych wersji materialu.")
            return 0
        for v in versions:
            print(f"#{v.id} status={v.status} model={v.model_name} prompt={v.prompt_version} created_at={v.created_at}")
        return 0
    finally:
        db.close()


def search(args: argparse.Namespace) -> int:
    from app.config import settings
    from app.indexing.embeddings import embed_texts
    from app.indexing.qdrant_client import get_client

    vector = embed_texts([args.query])[0]
    results = get_client().search(
        collection_name=settings.qdrant_collection, query_vector=vector, limit=args.limit
    )
    for r in results:
        print(f"score={r.score:.4f} heading={r.payload.get('heading_path')} block_id={r.payload.get('source_block_id')}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m app.cli")
    sub = parser.add_subparsers(dest="command", required=True)

    p_ingest = sub.add_parser("ingest-file", help="Rejestruje i ingestuje pojedynczy plik zrodlowy")
    p_ingest.add_argument("path")
    p_ingest.add_argument("--workspace", default="pomidor")
    p_ingest.add_argument("--kind", required=True, choices=["pdf_book", "pdf_presentation", "transcript"])
    p_ingest.add_argument(
        "--source-role",
        required=True,
        choices=["poradnik", "doradcze", "program_ochrony", "praktyka_prowadzacego"],
    )
    p_ingest.add_argument("--title", required=True)
    p_ingest.add_argument("--author", default=None)
    p_ingest.add_argument("--publisher", default=None)
    p_ingest.set_defaults(func=ingest_file)

    p_rebuild = sub.add_parser(
        "rebuild-structure",
        help="Odbudowuje document_sections/source_blocks dla istniejacej source_version",
    )
    p_rebuild.add_argument("source_version_id", type=int)
    p_rebuild.set_defaults(func=rebuild_structure)

    p_sync = sub.add_parser("sync-qdrant", help="Synchronizuje source_blocks danej wersji z Qdrant")
    p_sync.add_argument("source_version_id", type=int)
    p_sync.set_defaults(func=sync_qdrant)

    p_extract = sub.add_parser("extract-facts", help="Ekstrahuje source_statements/facts z blokow danej wersji")
    p_extract.add_argument("source_version_id", type=int)
    p_extract.set_defaults(func=extract_facts_cmd)

    p_resolve = sub.add_parser(
        "resolve-conditions", help="Ponownie mapuje warunki juz zapisanych statements danej wersji (bez LLM)"
    )
    p_resolve.add_argument("source_version_id", type=int)
    p_resolve.set_defaults(func=resolve_conditions_cmd)

    p_list = sub.add_parser("list-review-tasks", help="Lista zadan w kolejce weryfikacji")
    p_list.add_argument("--type", default=None, choices=["structure_review", "extraction_review", "condition_review", "conflict_review"])
    p_list.add_argument("--status", default="open", choices=["open", "resolved"])
    p_list.add_argument("--limit", type=int, default=20)
    p_list.set_defaults(func=list_review_tasks_cmd)

    p_decide = sub.add_parser("decide", help="Rozstrzyga zadanie z kolejki weryfikacji")
    p_decide.add_argument("task_id", type=int)
    p_decide.add_argument("action", choices=["approve", "reject"])
    p_decide.add_argument("--merge-into", default=None, help="Kod istniejacej condition_value do scalenia aliasu (tylko condition_review)")
    p_decide.add_argument("--decided-by", default="redaktor")
    p_decide.add_argument("--note", default=None)
    p_decide.set_defaults(func=decide_cmd)

    p_approve_fact = sub.add_parser(
        "approve-fact", help="Bezposrednio zatwierdza fact (candidate -> approved) bez review_task"
    )
    p_approve_fact.add_argument("fact_id", type=int)
    p_approve_fact.add_argument("--decided-by", default="redaktor")
    p_approve_fact.add_argument("--note", default=None)
    p_approve_fact.set_defaults(func=approve_fact_cmd)

    p_backfill = sub.add_parser(
        "backfill-evidence-status",
        help="Ustawia evidence_status='approved' dla evidence powiazanego z juz zatwierdzonymi statements/facts",
    )
    p_backfill.set_defaults(func=backfill_evidence_status_cmd)

    p_auto_approve = sub.add_parser(
        "auto-approve-qualitative-statements",
        help="Jednorazowo zatwierdza istniejace statementy bez liczby w cytacie (patrz docs/plans)",
    )
    p_auto_approve.set_defaults(func=auto_approve_qualitative_statements_cmd)

    p_auto_approve_facts = sub.add_parser(
        "auto-approve-facts-verified-number",
        help="Jednorazowo zatwierdza fakty z poprawna liczba+jednostka, ale niezgodnym cytatem (patrz docs/plans)",
    )
    p_auto_approve_facts.set_defaults(func=auto_approve_facts_with_verified_number_cmd)

    p_auto_approve_text_facts = sub.add_parser(
        "auto-approve-text-value-facts",
        help="Jednorazowo zatwierdza fakty bez liczby (value_text) niezaleznie od zgodnosci cytatu (patrz docs/plans)",
    )
    p_auto_approve_text_facts.set_defaults(func=auto_approve_text_value_facts_cmd)

    p_auto_approve_concepts = sub.add_parser(
        "auto-approve-pending-concepts",
        help="Jednorazowo zatwierdza wszystkie candidate Concept - kategoryzacja pojec oddana AI (patrz docs/plans)",
    )
    p_auto_approve_concepts.set_defaults(func=auto_approve_pending_concepts_cmd)

    p_auto_approve_condition_values = sub.add_parser(
        "auto-approve-pending-condition-values",
        help="Jednorazowo zatwierdza candidate ConditionValue pod juz zatwierdzonym wymiarem i ponownie rozwiazuje warunki (patrz docs/plans)",
    )
    p_auto_approve_condition_values.set_defaults(func=auto_approve_pending_condition_values_cmd)

    p_backfill_concepts = sub.add_parser(
        "backfill-concept-review",
        help="Tworzy retroaktywnie concept_review dla istniejacych candidate Concept (patrz docs/plans)",
    )
    p_backfill_concepts.add_argument("--min-facts", type=int, default=0)
    p_backfill_concepts.set_defaults(func=backfill_concept_review_cmd)

    p_compare = sub.add_parser("compare-facts", help="Porownuje zatwierdzone facts dla subject+concept")
    p_compare.add_argument("--subject", required=True)
    p_compare.add_argument("--concept", required=True)
    p_compare.set_defaults(func=compare_facts_cmd)

    p_generate = sub.add_parser("generate-document", help="Generuje material wedlug szablonu (Etap C)")
    p_generate.add_argument("--template", default="wysiew_rozsada_pomidora")
    p_generate.set_defaults(func=generate_document_cmd)

    p_list_docs = sub.add_parser("list-document-versions", help="Lista wygenerowanych wersji materialu")
    p_list_docs.add_argument("--limit", type=int, default=20)
    p_list_docs.set_defaults(func=list_document_versions_cmd)

    p_search = sub.add_parser("search", help="Testowe zapytanie semantyczne do Qdrant")
    p_search.add_argument("query")
    p_search.add_argument("--limit", type=int, default=5)
    p_search.set_defaults(func=search)

    return parser


def main() -> None:
    args = build_parser().parse_args()
    sys.exit(args.func(args))


if __name__ == "__main__":
    main()
