"""Wylaczenie HTTP Basic Auth (app/api/auth.py) w testach - TestClient(app)
uzywany w tests/test_editor_routes.py i tests/test_viewer_review_and_concepts.py
inaczej dostawalby wszedzie 401 zamiast oczekiwanych odpowiedzi. Override
przez FastAPI dependency_overrides (idiomatyczny, oficjalny sposob), nie
przez wylaczanie auth warunkowo w kodzie produkcyjnym."""

from app.api.auth import verify_credentials
from app.api.main import app

app.dependency_overrides[verify_credentials] = lambda: "test-user"
