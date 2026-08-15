from fastapi import Depends, FastAPI

from app.api.auth import verify_credentials
from app.api.routers.editor import router as editor_router
from app.api.routers.viewer import router as viewer_router

# dependencies=[...] na poziomie aplikacji dziala globalnie dla KAZDEJ trasy,
# w tym tych z include_router ponizej (patrz docs/plans, 2026-08-15 - appka
# wychodzi na publiczny adres, wczesniej nie mial byc potrzebny login).
app = FastAPI(title="Ogrodnik MVP — Etap A", dependencies=[Depends(verify_credentials)])
app.include_router(viewer_router)
app.include_router(editor_router)


@app.get("/health")
def health() -> dict:
    return {"status": "ok"}
