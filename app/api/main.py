from fastapi import FastAPI

app = FastAPI(title="Ogrodnik MVP — Etap A")


@app.get("/health")
def health() -> dict:
    return {"status": "ok"}
