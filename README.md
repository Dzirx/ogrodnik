# Ogrodnik MVP

System do tworzenia materiałów szkoleniowych o uprawie pomidora z
ugruntowaniem w źródłach. Architektura: `architektura-mvp-v3 (1).md`.
Plan i status wdrożenia Etapu A: `docs/plans/etap-a-source-ingest.md`.

## Uruchomienie (dev)

```bash
cp .env.example .env   # uzupełnij OPENAI_API_KEY
docker compose up -d
docker compose exec api alembic upgrade head
curl http://localhost:8000/health
```
