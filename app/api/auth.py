"""HTTP Basic Auth - jeden login/haslo z .env (patrz docs/plans, 2026-08-15:
appka wychodzi na publiczny adres VPS, wczesniej (§4 architektury: "jeden
workspace i jeden redaktor") nie mial byc potrzebny zaden mechanizm logowania,
bo dostep byl tylko lokalny). Natywne okno przegladarki zamiast wlasnej
strony logowania - brak sesji/ciasteczek/CSRF do utrzymania, mniej okazji do
bledu przy szybkim wdrozeniu."""

import secrets

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPBasic, HTTPBasicCredentials

from app.config import settings

_security = HTTPBasic()


def verify_credentials(credentials: HTTPBasicCredentials = Depends(_security)) -> str:
    # secrets.compare_digest (nie ==) - stala-czasowa, chroni przed atakiem
    # czasowym probujacym odgadnac haslo znak po znaku.
    correct_username = secrets.compare_digest(credentials.username, settings.auth_username)
    correct_password = secrets.compare_digest(credentials.password, settings.auth_password)
    if not (correct_username and correct_password):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Nieprawidlowy login lub haslo",
            headers={"WWW-Authenticate": "Basic"},
        )
    return credentials.username
