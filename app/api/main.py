from fastapi import FastAPI

from app.api.routers.viewer import router as viewer_router

app = FastAPI(title="Ogrodnik MVP — Etap A")
app.include_router(viewer_router)


@app.get("/health")
def health() -> dict:
    return {"status": "ok"}
