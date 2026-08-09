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
from app.worker.tasks import ingest_source_version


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


def ingest_file(args: argparse.Namespace) -> int:
    db = SessionLocal()
    try:
        workspace = _get_or_create_workspace(db, args.workspace)

        source = Source(
            workspace_id=workspace.id,
            kind=args.kind,
            title=args.title,
            author=args.author,
            publisher=args.publisher,
            source_role=args.source_role,
            rights_status="confirmed",
        )
        db.add(source)
        db.commit()

        sha256 = sha256_file(args.path)
        with open(args.path, "rb") as f:
            original_bytes = f.read()

        ext = args.path.rsplit(".", 1)[-1]
        object_key = f"sources/{source.id}/original.{ext}"
        ensure_bucket()
        upload_bytes(object_key, original_bytes)

        version = SourceVersion(source_id=source.id, sha256=sha256, object_key=object_key)
        db.add(version)
        db.commit()

        print(
            f"Zarejestrowano source_id={source.id} source_version_id={version.id}; "
            f"wysylam do kolejki 'ingest'..."
        )

        job = ingest_queue.enqueue(ingest_source_version, version.id, job_timeout=1800)
        job = _wait_for_job(job)

        db.refresh(version)
        print(f"Status ingestu: {version.extraction_status} (job={job.get_status()})")
        if job.get_status() == "failed":
            print(job.exc_info, file=sys.stderr)
        return 0 if version.extraction_status == "done" else 1
    finally:
        db.close()


def rebuild_structure(args: argparse.Namespace) -> int:
    job = ingest_queue.enqueue(build_structure, args.source_version_id, job_timeout=1800)
    job = _wait_for_job(job)
    print(f"rebuild-structure zakonczony: job={job.get_status()}")
    if job.get_status() == "failed":
        print(job.exc_info, file=sys.stderr)
        return 1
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

    return parser


def main() -> None:
    args = build_parser().parse_args()
    sys.exit(args.func(args))


if __name__ == "__main__":
    main()
