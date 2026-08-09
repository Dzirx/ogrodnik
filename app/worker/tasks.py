from app.extraction.pipeline import extract_facts_for_version as extract_facts
from app.indexing.sync import sync_source_version as sync_to_qdrant
from app.ingest.pipeline import ingest_source_version

__all__ = ["ingest_source_version", "sync_to_qdrant", "extract_facts"]
