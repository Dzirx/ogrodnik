from qdrant_client import QdrantClient
from qdrant_client.models import Distance, VectorParams

from app.config import settings

# text-embedding-3-large
EMBEDDING_DIM = 3072

_client = QdrantClient(url=settings.qdrant_url)


def get_client() -> QdrantClient:
    return _client


def ensure_collection() -> None:
    existing = {c.name for c in _client.get_collections().collections}
    if settings.qdrant_collection not in existing:
        _client.create_collection(
            collection_name=settings.qdrant_collection,
            vectors_config=VectorParams(size=EMBEDDING_DIM, distance=Distance.COSINE),
        )
